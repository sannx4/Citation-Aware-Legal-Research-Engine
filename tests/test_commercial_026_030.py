"""All test PDFs and attestations are synthetic, isolated and never counted in a real workspace."""
import csv,io,json,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import redirect_stdout,closing
import fitz
from src.ingestion.commercial_intake import atomic_csv,sha_file,connect
from src.ingestion.commercial_page_ocr import OCRConfig
from src.ingestion.commercial_release import (milestone,create_release,load_release,current_release,
    activate_release,manifest_path,object_path,release_db,state_dir)
from src.processing.commercial_phase1 import demo,phase_qa,preview
from src.processing.commercial_evidence import chunks_for_page,verify_span,version_id
from src.preprocessing.commercial_language import describe_script,page_language

ROOT=Path(__file__).resolve().parents[1]
class Phase1Tests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.root=Path(td.name)
        self.raw=self.root/"data/raw";self.cases=self.raw/"sample_cases";self.cases.mkdir(parents=True)
        self.policy=self.raw/"commercial_source_policy.csv";self.manifest=self.raw/"manifest_deduped.csv";self.proof=self.raw/"evidence.csv"
        self.approval()
        self.docs=[];self.proofs=[];self.add("CASE_A");self.write()
    def approval(self,status="APPROVED",scope="research"):
        fields="source status scopes allowed_hosts evidence reviewed_on expires_on".split()
        atomic_csv(self.policy,fields,[dict(source="local",status=status,scopes=scope,allowed_hosts="",evidence="TEST ONLY",reviewed_on="2000-01-01",expires_on="")])
    def add(self,did):
        path=self.cases/(did+".pdf")
        with fitz.open() as pdf:
            p=pdf.new_page();p.insert_text((50,80),"Synthetic fixture "+did+"\nThe invented record is not a legal case.")
            pdf.save(path)
        self.docs.append(dict(document_id=did,source="local",document_type="judgment",title=did,court="Fictional",year="2020",file_name=path.name,file_path="",url=""))
        # Simulated reviewer attestation exercises the real-path gate in a temp dir.
        self.proofs.append(dict(document_id=did,sha256=sha_file(path),source_observed_at="2000-01-01T00:00:00+00:00",acquired_at="2000-01-01T00:00:00+00:00",evidence_ref="TEST ONLY",reviewer="test",real_document="true"))
    def write(self):
        atomic_csv(self.manifest,list(self.docs[0]),self.docs);atomic_csv(self.proof,list(self.proofs[0]),self.proofs)
    def run_m(self,execute=False,scope="research"):
        with redirect_stdout(io.StringIO()):return milestone(self.root,self.manifest,self.proof,scope,execute)
    def make_release(self):
        return create_release(self.root,self.run_m(True),"research")
    def test_script_fixtures(self):
        rows=[json.loads(x) for x in (ROOT/"tests/fixtures/commercial_026_030/language_gold.jsonl").read_text(encoding="utf-8").splitlines()]
        for r in rows:
            info=describe_script(r["text"],"eng+hin+tam")
            self.assertEqual(set(info["scripts"]),set(r["scripts"]))
            self.assertIsNone(info["translation"]);self.assertFalse(info["language_verified"])
    def test_shared_script_not_language(self):
        info=describe_script("यह एक उदाहरण है","hin")
        self.assertEqual(info["language_tag"],"und-Deva");self.assertTrue(info["needs_review"])
    def test_unsupported_language_review(self):
        self.assertTrue(describe_script("日本語","eng")["needs_review"])
        self.assertTrue(describe_script("","eng")["needs_review"])
    def test_native_preservation(self):
        result=page_language(dict(page_number=1,native_text="தமிழ்",languages_requested="eng+tam",canonical_text="தமிழ்",ocr_text="different",needs_review=True))
        self.assertTrue(result["native_text_preserved"]);self.assertTrue(result["needs_review"])
    def test_exact_evidence(self):
        text="   ภาษาไทย  Tamil தமிழ்\n\n A paragraph — test.   "
        chunks=chunks_for_page("ABC","a"*64,0,text,12,3)
        self.assertGreater(len(chunks),1)
        for c in chunks:self.assertEqual(verify_span(c,"ABC","a"*64,0,text),text[c["start_char"]:c["end_char"]])
    def test_stale_version(self):
        c=chunks_for_page("ABC","a"*64,0,"Example")[0]
        with self.assertRaisesRegex(ValueError,"stale_document_version"):verify_span(c,"ABC","b"*64,0,"Example")
    def test_wrong_page_hash(self):
        c=chunks_for_page("ABC","a"*64,0,"Example")[0]
        with self.assertRaisesRegex(ValueError,"page_evidence_mismatch"):verify_span(c,"ABC","a"*64,0,"Changed")
    def test_tampered_span(self):
        c=chunks_for_page("ABC","a"*64,0,"Example")[0];c["chunk_text"]="wrong"
        with self.assertRaisesRegex(ValueError,"evidence_text_mismatch"):verify_span(c,"ABC","a"*64,0,"Example")
    def test_no_approval(self):
        self.approval("PENDING");r=self.run_m(True)
        self.assertEqual(r["verified_unique_documents"],0);self.assertEqual(r["shortfall"],1000)
        self.assertFalse((state_dir(self.root)/"objects").exists())
    def test_reviewed_but_not_ingested(self):
        r=self.run_m();self.assertEqual(r["reviewed_local_candidates"],1);self.assertEqual(r["verified_unique_documents"],0)
    def test_verified_intake_count_and_idempotency(self):
        for _ in range(2):
            r=self.run_m(True);self.assertEqual(r["verified_unique_documents"],1);self.assertEqual(r["shortfall"],999)
    def test_synthetic_prefix_exclusion(self):
        self.add("SYNTH_ARTIFACT");self.write()
        r=self.run_m(True);self.assertEqual(r["verified_unique_documents"],1)
        self.assertEqual(r["exclusion_reasons"]["real_source_evidence_required"],1)
    def test_wrong_scope(self):
        self.run_m(True);r=self.run_m(False,"commercial");self.assertEqual(r["verified_unique_documents"],0)
    def test_missing_attestation(self):
        self.proofs[0]["reviewer"]="";self.write();self.assertEqual(self.run_m(True)["verified_unique_documents"],0)
    def test_empty_release_rejected(self):
        with self.assertRaisesRegex(ValueError,"empty_release"):create_release(self.root,self.run_m(),"research")
    def test_create_verify_and_rollback(self):
        first=self.make_release();self.add("CASE_B");self.write();second=self.make_release()
        self.assertEqual(second["documents"],2)
        r=activate_release(self.root,first["release_id"],"research",second["release_id"])
        self.assertEqual(r["documents"],1)
        rid,m=current_release(self.root,"research");self.assertEqual(rid,first["release_id"])
        self.assertEqual(len(m["members"]),1)
        with self.assertRaisesRegex(ValueError,"stale_latest_pointer"):activate_release(self.root,second["release_id"],"research",second["release_id"])
    def test_rollback_to_superseded_document(self):
        from src.ingestion.commercial_review import review_version
        first=self.make_release();old=self.proofs[0]["sha256"]
        path=self.cases/"CASE_A.pdf";path.unlink()
        with fitz.open() as pdf:
            pdf.new_page().insert_text((50,80),"Synthetic revised fixture")
            pdf.save(path)
        new=sha_file(path);self.proofs[0]["sha256"]=new;self.write()
        pending=self.run_m(True);self.assertEqual(pending["verified_unique_documents"],0)
        review_version(state_dir(self.root),self.policy,"CASE_A",new,"APPROVE_REVISION","test","TEST ONLY","research",old)
        second=self.make_release();self.assertEqual(second["documents"],1)
        activate_release(self.root,first["release_id"],"research",second["release_id"])
        self.assertEqual(current_release(self.root,"research")[1]["members"][0]["record"]["expected_sha256"],old)
    def test_scope_bound_release(self):
        first=self.make_release()
        with self.assertRaisesRegex(ValueError,"release_missing_or_wrong_scope"):load_release(self.root,first["release_id"],"commercial")
    def test_immutable_db(self):
        self.make_release()
        with closing(release_db(self.root)) as c:
            with self.assertRaises(sqlite3.IntegrityError):c.execute("DELETE FROM releases")
    def test_tampered_manifest(self):
        a=self.make_release();p=manifest_path(self.root,a["release_id"]);x=json.loads(p.read_text());x["scope"]="commercial";p.write_text(json.dumps(x))
        with self.assertRaisesRegex(ValueError,"release_manifest_integrity_failure"):load_release(self.root,a["release_id"],"research")
    def test_tampered_object(self):
        a=self.make_release();p=object_path(self.root,self.proofs[0]["sha256"]);p.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError,"archive_integrity_failure"):load_release(self.root,a["release_id"],"research")
    def test_revoked_source(self):
        a=self.make_release();self.approval("DENIED")
        with self.assertRaisesRegex(ValueError,"source_not_approved"):load_release(self.root,a["release_id"],"research")
    def test_deleted_source(self):
        a=self.make_release();self.policy.write_text("source,status,scopes,allowed_hosts,evidence,reviewed_on,expires_on\n")
        with self.assertRaisesRegex(ValueError,"source_not_approved"):load_release(self.root,a["release_id"],"research")
    def test_phase_qa_blocked(self):
        r=phase_qa(self.root,self.run_m(),OCRConfig())
        self.assertEqual(r["phase_status"],"BLOCKED");self.assertIsNone(r["documents_per_second"])
    def test_phase_qa_and_preview(self):
        self.make_release();r=phase_qa(self.root,self.run_m(),OCRConfig())
        self.assertEqual(r["processed"],1);self.assertGreater(r["results"][0]["verified_spans"],0)
        data=json.loads((Path(r["output"])/"documents/CASE_A.json").read_text(encoding="utf-8"))
        chunk=data["chunks"][0];file=self.root/"chunk.json";file.write_text(json.dumps(chunk),encoding="utf-8")
        self.assertEqual(preview(self.root,"research",file)["excerpt"],chunk["chunk_text"])
        self.approval("DENIED")
        with self.assertRaisesRegex(ValueError,"source_not_approved"):preview(self.root,"research",file)
    def test_demo(self):
        fixture=self.root/"tests/fixtures/commercial_026_030";fixture.mkdir(parents=True)
        (fixture/"language_gold.jsonl").write_bytes((ROOT/"tests/fixtures/commercial_026_030/language_gold.jsonl").read_bytes())
        r=demo(self.root,OCRConfig(languages="eng+hin+tam"));self.assertEqual(r["script_matches"],8)
        self.assertEqual(r["real_corpus_documents_added"],0)
    def test_legacy_unchanged(self):
        existing=self.root/"data/processed/legal_chunks.jsonl";existing.parent.mkdir(parents=True);existing.write_text('{"legacy":true}\n')
        before=sha_file(existing);self.make_release();self.assertEqual(before,sha_file(existing))
if __name__=="__main__":unittest.main()
