"""Regression tests using only generated PDFs and temporary directories."""
from __future__ import annotations
import csv
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

import fitz

from src.ingestion.commercial_intake import (
    Record, baseline, intake, parse_manifest, policy_decision, sha_file,
    resolve_local_pdf, load_policy,
)
from src.ingestion.commercial_bridge import validate_export, process_export
from src.ingestion.commercial_benchmark import benchmark

FIELDS = ["document_id","source","document_type","title","court","year","file_name","file_path","url","sha256"]

class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = self.root / "data" / "raw"
        self.cases = self.raw / "sample_cases"
        self.cases.mkdir(parents=True)
        self.manifest = self.raw / "manifest_deduped.csv"
        self.policy = self.raw / "commercial_source_policy.csv"
        self.state = self.root / "data" / "processed" / "commercial"
        self.approve()
        self.pdf("A.pdf","Synthetic test A")
        self.rows = [self.row("A")]
        self.write()
    def approve(self,status="APPROVED",scope="research",evidence="synthetic fixture",review="2000-01-01",expiry="",hosts=""):
        self.policy.write_text("source,status,scopes,allowed_hosts,evidence,reviewed_on,expires_on\n"
                               f"local,{status},{scope},{hosts},{evidence},{review},{expiry}\n",encoding="utf-8")
    def pdf(self,name,body):
        with fitz.open() as doc:
            page=doc.new_page()
            page.insert_text((72,72),body)
            doc.save(self.cases/name)
    def row(self,did,**kw):
        return dict({"document_id":did,"source":"local","document_type":"judgment","title":did,
                     "court":"Synthetic fixture","year":"2020","file_name":did+".pdf",
                     "file_path":"","url":"","sha256":""},**kw)
    def write(self):
        with self.manifest.open("w",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader(); w.writerows(self.rows)
    def run_intake(self,scope="research",resume=None,**kw):
        with redirect_stdout(io.StringIO()):
            return intake(self.root,self.manifest,self.policy,scope,resume,**kw)
    def result_rows(self,result):
        p=self.state/"runs"/result["run_id"]/"intake_results.csv"
        with p.open(encoding="utf-8",newline="") as f: return list(csv.DictReader(f))
    def first(self,result):
        return self.result_rows(result)[0]
    def test_baseline_readonly(self):
        h=sha_file(self.manifest)
        r=baseline(self.root,self.state)
        self.assertTrue(r["artifacts"][0]["exists"])
        self.assertEqual(h,sha_file(self.manifest))
    def test_pending_blocks_before_archive(self):
        self.approve(status="PENDING")
        r=self.run_intake()
        self.assertEqual(r["statuses"],{"BLOCKED":1})
        self.assertFalse((self.state/"objects").exists())
    def test_scope_separate(self):
        self.assertEqual(self.run_intake("commercial")["statuses"],{"BLOCKED":1})
    def test_approval_evidence_required(self):
        self.approve(evidence="")
        self.assertEqual(self.first(self.run_intake())["reason"],"approval_evidence_missing")
    def test_expiry(self):
        self.approve(expiry="2001-01-01")
        self.assertEqual(self.first(self.run_intake())["reason"],"approval_expired")
    def test_future_approval(self):
        self.approve(review="9999-01-01")
        self.assertEqual(self.first(self.run_intake())["reason"],"approval_review_date_future")
    def test_domain(self):
        self.approve(hosts="example.org")
        self.rows=[self.row("A",url="https://example.org.evil.test/a")]; self.write()
        self.assertEqual(self.first(self.run_intake())["reason"],"source_host_not_approved")
    def test_missing_host_url(self):
        self.approve(hosts="example.org")
        self.assertEqual(self.first(self.run_intake())["reason"],"missing_source_url")
    def test_same_host_https(self):
        self.approve(hosts="example.org")
        self.rows=[self.row("A",url="https://example.org/a")]; self.write()
        self.assertEqual(self.run_intake()["statuses"],{"READY":1})
    def test_manifest_conflicts(self):
        self.rows.append(self.row("A",title="other")); self.write()
        records,rejected=parse_manifest(self.manifest)
        self.assertEqual(records,[]); self.assertEqual(rejected[0]["reason"],"conflicting_document_id")
    def test_identical_manifest_repeated(self):
        self.rows.append(self.row("A")); self.write()
        self.assertEqual(len(parse_manifest(self.manifest)[0]),1)
    def test_malformed_id(self):
        self.rows=[self.row("../x")]; self.write()
        self.assertEqual(parse_manifest(self.manifest)[1][0]["reason"],"invalid_document_id")
    def test_malformed_filename(self):
        self.rows=[self.row("A",file_name="../A.pdf")]; self.write()
        self.assertEqual(parse_manifest(self.manifest)[1][0]["reason"],"invalid_pdf_filename")
    def test_windows_reserved_names(self):
        self.rows=[self.row("CON")]; self.write()
        self.assertEqual(parse_manifest(self.manifest)[1][0]["reason"],"invalid_document_id")
        self.rows=[self.row("A",file_name="NUL.pdf")]; self.write()
        self.assertEqual(parse_manifest(self.manifest)[1][0]["reason"],"invalid_pdf_filename")
    def test_casefold_manifest_collision(self):
        self.rows.append(self.row("a")); self.write()
        records,rejected=parse_manifest(self.manifest)
        self.assertEqual(len(records),0)
        self.assertEqual(len(rejected),2)
    def test_casefold_cross_run_collision(self):
        self.run_intake()
        shutil.copyfile(self.cases/"A.pdf",self.cases/"other.pdf")
        self.rows=[self.row("a",file_name="other.pdf")]; self.write()
        self.assertEqual(self.first(self.run_intake())["reason"],"case_insensitive_document_id_collision")
    def test_legacy_windows_path(self):
        self.rows=[self.row("A",file_path=r"D:\old\data\raw\sample_cases\A.pdf")]; self.write()
        self.assertEqual(self.run_intake()["exported_documents"],1)
    def test_path_traversal(self):
        self.rows=[self.row("A",file_path="../A.pdf")]; self.write()
        self.assertEqual(self.first(self.run_intake())["reason"],"path_outside_raw")
    def test_filename_mismatch(self):
        self.rows=[self.row("A",file_path=r"D:\old\Other.pdf")]; self.write()
        self.assertEqual(self.first(self.run_intake())["reason"],"file_name_path_mismatch")
    def test_html_disguised_as_pdf(self):
        (self.cases/"A.pdf").write_text("<html>blocked</html>")
        self.assertEqual(self.first(self.run_intake())["reason"],"invalid_pdf_signature")
    def test_truncated_pdf(self):
        (self.cases/"A.pdf").write_bytes(b"%PDF-1.7\n broken")
        self.assertEqual(self.run_intake()["statuses"],{"FAILED":1})
    def test_hash_mismatch(self):
        self.rows=[self.row("A",sha256="0"*64)]; self.write()
        self.assertEqual(self.first(self.run_intake())["reason"],"expected_hash_mismatch")
    def test_size_limit(self):
        self.assertEqual(self.first(self.run_intake(max_bytes=10))["reason"],"pdf_size_limit")
    def test_missing_retry_resume(self):
        (self.cases/"A.pdf").unlink()
        r=self.run_intake(); self.assertEqual(r["statuses"],{"FAILED":1})
        self.pdf("A.pdf","restored synthetic fixture")
        r2=self.run_intake(resume=r["run_id"])
        self.assertEqual(r2["statuses"],{"READY":1})
        self.assertEqual(self.first(r2)["attempts"],"2")
    def test_resume_different_inputs_rejected(self):
        r=self.run_intake(); self.rows=[self.row("A",title="new")]; self.write()
        with self.assertRaisesRegex(ValueError,"resume_requires_same"):
            self.run_intake(resume=r["run_id"])
    def test_idempotent(self):
        a=self.run_intake(); b=self.run_intake()
        self.assertEqual(a["statuses"],{"READY":1}); self.assertEqual(b["statuses"],{"UNCHANGED":1})
        self.assertEqual(len(list((self.state/"objects").rglob("*.pdf"))),1)
    def test_duplicate_review(self):
        shutil.copyfile(self.cases/"A.pdf",self.cases/"B.pdf")
        self.rows.append(self.row("B")); self.write()
        r=self.run_intake()
        self.assertEqual(r["statuses"],{"READY":1,"REVIEW":1})
        self.assertEqual(r["exported_documents"],1)
        self.assertEqual(self.result_rows(r)[1]["reason"],"identical_bytes_other_document")
    def test_changed_bytes_review(self):
        first=self.run_intake()
        (self.cases/"A.pdf").unlink()
        self.pdf("A.pdf","NEW synthetic content")
        second=self.run_intake()
        self.assertEqual(first["exported_documents"],1)
        self.assertEqual(second["statuses"],{"REVIEW":1})
        self.assertEqual(second["exported_documents"],0)
        self.assertEqual(len(list((self.state/"objects").rglob("*.pdf"))),2)
    def test_export_and_bridge_checks(self):
        r=self.run_intake()
        path,recs,scope=validate_export(self.root,r["run_id"],self.policy)
        self.assertEqual(len(recs),1); self.assertEqual(scope,"research")
        self.assertTrue(path.exists()); self.assertEqual(sha_file(Path(recs[0].file_path)),recs[0].expected_sha256)
        self.approve(status="DENIED")
        with self.assertRaisesRegex(ValueError,"source_not_approved"):
            validate_export(self.root,r["run_id"],self.policy)
    def test_tampered_export(self):
        r=self.run_intake()
        path=self.state/"runs"/r["run_id"]/"manifest_ready.csv"
        with path.open("a",encoding="utf-8") as f: f.write("tamper\n")
        with self.assertRaisesRegex(ValueError,"integrity"):
            validate_export(self.root,r["run_id"],self.policy)
    def test_tampered_archive(self):
        r=self.run_intake(); asset=next((self.state/"objects").rglob("*.pdf")); asset.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError,"integrity"):
            validate_export(self.root,r["run_id"],self.policy)
    def test_actual_processor_isolated(self):
        r=self.run_intake()
        old=sha_file(self.manifest)
        with redirect_stdout(io.StringIO()):
            result=process_export(self.root,r["run_id"],self.policy)
        self.assertEqual(result["processed_verified_documents"],1)
        self.assertEqual(result["failed_document_ids"],[])
        self.assertFalse((self.root/"data"/"processed"/"documents").exists())
        self.assertEqual(old,sha_file(self.manifest))
    def test_synthetic_benchmark(self):
        with redirect_stdout(io.StringIO()):
            r=benchmark(5)
        self.assertEqual(r["first_ready"],5)
        self.assertEqual(r["repeat_unchanged"],5)

if __name__ == "__main__":
    unittest.main()
