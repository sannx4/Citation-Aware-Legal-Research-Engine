"""Run the existing canonical processor against an intake export in isolation."""
from __future__ import annotations
import argparse
import csv
import importlib
import json
import sys
import uuid
from contextlib import closing
from pathlib import Path

from src.ingestion.commercial_intake import (
    ROOT, ID_RE, SHA_RE, Record, atomic_json, connect, inside,
    load_policy, parse_manifest, policy_decision, sha_file,
)

def validate_export(root: Path, run_id: str, policy_path: Path) -> tuple[Path, list[Record], str]:
    if not ID_RE.fullmatch(run_id):
        raise ValueError("invalid_run_id")
    state = root / "data" / "processed" / "commercial"
    export = state / "runs" / run_id / "manifest_ready.csv"
    summary = json.loads(export.with_name("summary.json").read_text(encoding="utf-8"))
    if summary["run_id"] != run_id or summary["export_manifest_sha256"] != sha_file(export):
        raise ValueError("export_manifest_integrity_failure")
    records, rejected = parse_manifest(export)
    if rejected or not records or len(records) != summary["exported_documents"]:
        raise ValueError("export_empty_or_invalid")
    policy = load_policy(policy_path)
    scope = summary["scope"]
    with closing(connect(state)) as conn:
        run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None or run["scope"] != scope or run["fingerprint"] != summary["input_fingerprint"]:
            raise ValueError("export_run_mismatch")
        for rec in records:
            reason = policy_decision(rec, policy, scope)
            if reason:
                raise ValueError(f"{rec.document_id}: {reason}")
            job = conn.execute("SELECT * FROM jobs WHERE run_id=? AND document_id=?", (run_id,rec.document_id)).fetchone()
            if job is None or job["status"] not in {"READY","UNCHANGED"} or job["sha256"] != rec.expected_sha256:
                raise ValueError("export_job_mismatch")
            raw = Record(**json.loads(job["payload"]))
            fields = ("document_id","source","document_type","title","court","year","file_name","url")
            if any(getattr(raw,k) != getattr(rec,k) for k in fields):
                raise ValueError("export_metadata_mismatch")
            sha = rec.expected_sha256
            current = conn.execute("SELECT * FROM versions WHERE document_id=? AND status='CURRENT'",
                                   (rec.document_id,)).fetchone()
            if current is None or current["sha256"] != sha or current["source"] != rec.source:
                raise ValueError("export_current_version_mismatch")
            if not SHA_RE.fullmatch(sha):
                raise ValueError("invalid_export_hash")
            asset = Path(rec.file_path)
            expected = state / "objects" / sha[:2] / (sha + ".pdf")
            if (asset.resolve() != expected.resolve() or not inside(asset, state / "objects")
                or not asset.is_file() or sha_file(asset) != sha):
                raise ValueError("export_asset_integrity_failure")
    return export, records, scope

def process_export(root: Path, run_id: str, policy_path: Path) -> dict:
    export, records, scope = validate_export(root, run_id, policy_path)
    legacy = importlib.import_module("src.processing.process_corpus")
    out = export.parent / "processing" / uuid.uuid4().hex
    # No changes to the existing module source or canonical paths on disk.
    overrides = {
        "PROJECT_ROOT": root,
        "RAW_DIR": root / "data" / "raw",
        "RAW_CASES_DIR": root / "data" / "processed" / "commercial" / "objects",
        "CANONICAL_MANIFEST_PATH": export,
        "PROCESSED_DIR": out,
        "TEXT_OUTPUT_DIR": out / "text",
        "DOCUMENT_OUTPUT_DIR": out / "documents",
        "PROCESSING_MANIFEST_PATH": out / "corpus_processing_manifest.csv",
        "REPORTS_DIR": out / "reports",
        "QUALITY_REPORT_PATH": out / "reports" / "corpus_text_quality_report.csv",
    }
    if not all(hasattr(legacy, key) for key in overrides) or not callable(getattr(legacy,"process_corpus",None)):
        raise RuntimeError("Existing processor contract changed; inspect before adapting.")
    originals = {key: getattr(legacy,key) for key in overrides}
    try:
        for key,value in overrides.items():
            setattr(legacy,key,value)
        legacy.process_corpus(force=True)
    finally:
        for key,value in originals.items():
            setattr(legacy,key,value)
    with (out / "corpus_processing_manifest.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    expected_ids = {rec.document_id for rec in records}
    expected_hashes = {rec.document_id:rec.expected_sha256 for rec in records}
    successful = set()
    for row in rows:
        did = row.get("document_id","")
        path = out / "documents" / (did + ".json")
        if did not in expected_ids or row.get("status") != "success" or not path.is_file():
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        if row.get("sha256") == expected_hashes[did] and doc.get("sha256") == expected_hashes[did] and doc.get("document_id") == did:
            successful.add(did)
    report = {"run_id": run_id, "scope": scope, "input_documents": len(expected_ids),
              "processed_verified_documents": len(successful),
              "failed_document_ids": sorted(expected_ids-successful),
              "output_directory": str(out), "ocr_review_still_required": True}
    atomic_json(out / "bridge_summary.json", report)
    return report

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    policy = args.policy or root / "data" / "raw" / "commercial_source_policy.csv"
    try:
        if args.verify_only:
            path, rows, scope = validate_export(root,args.run_id,policy)
            print(json.dumps({"manifest":str(path),"verified_documents":len(rows),"scope":scope},indent=2))
            return 0
        report = process_export(root,args.run_id,policy)
        print(json.dumps(report,indent=2))
        return 2 if report["failed_document_ids"] else 0
    except (OSError,ValueError,RuntimeError,ImportError,KeyError) as exc:
        print(f"Bridge failed: {exc}",file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
