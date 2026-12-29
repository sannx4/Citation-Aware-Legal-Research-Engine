"""Synthetic local corpus throughput test; never imports fixtures into real corpus."""
from __future__ import annotations
import argparse
import csv
import json
import platform
import tempfile
import time
from pathlib import Path
import fitz

from src.ingestion.commercial_intake import ROOT, atomic_json, intake, now

def build_fixture(root: Path, count: int) -> tuple[Path, Path]:
    raw = root / "data" / "raw"
    cases = raw / "sample_cases"
    cases.mkdir(parents=True)
    manifest = raw / "manifest_deduped.csv"
    policy = raw / "commercial_source_policy.csv"
    policy.write_text("source,status,scopes,allowed_hosts,evidence,reviewed_on,expires_on\nsynthetic,APPROVED,research,,test fixture only,2000-01-01,\n", encoding="utf-8")
    with manifest.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=["document_id","source","document_type","title","court","year","file_name"])
        writer.writeheader()
        for n in range(count):
            did=f"SYNTH_{n:06d}"
            name=did+".pdf"
            with fitz.open() as doc:
                page=doc.new_page()
                page.insert_text((72,72),f"Synthetic test fixture {n}. Not an actual judgment.")
                doc.save(cases/name)
            writer.writerow({"document_id":did,"source":"synthetic","document_type":"judgment",
                             "title":did,"court":"Synthetic fixture","year":"2020","file_name":name})
    return manifest,policy

def benchmark(count: int) -> dict:
    if not 1 <= count <= 10000:
        raise ValueError("Synthetic count must be between 1 and 10,000.")
    with tempfile.TemporaryDirectory(prefix="legal-synthetic-") as tmp:
        root=Path(tmp)
        start=time.perf_counter()
        manifest,policy=build_fixture(root,count)
        fixture_seconds=time.perf_counter()-start
        start=time.perf_counter()
        first=intake(root,manifest,policy,"research")
        first_seconds=time.perf_counter()-start
        start=time.perf_counter()
        second=intake(root,manifest,policy,"research")
        repeat_seconds=time.perf_counter()-start
        assert first["statuses"] == {"READY":count}, first
        assert second["statuses"] == {"UNCHANGED":count}, second
        assert second["exported_documents"] == count
        return {"dataset":"SYNTHETIC PDFs - NOT REAL LEGAL CORPUS",
                "requested":count,"first_ready":first["exported_documents"],
                "repeat_unchanged":second["statuses"]["UNCHANGED"],
                "fixture_creation_seconds":round(fixture_seconds,3),
                "first_intake_seconds":round(first_seconds,3),
                "repeat_intake_seconds":round(repeat_seconds,3),
                "first_documents_per_second":round(count/max(first_seconds,1e-9),2),
                "platform":platform.platform(),"python":platform.python_version(),
                "pymupdf":fitz.VersionBind,"measured_at":now(),
                "notes":"Temporary fixture directory removed. This is not a production load or legal accuracy test."}

def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count",type=int,default=1000)
    parser.add_argument("--output",type=Path,default=ROOT/"data"/"processed"/"commercial"/"synthetic_benchmark.json")
    args=parser.parse_args()
    result=benchmark(args.count)
    atomic_json(args.output,result)
    print(json.dumps(result,indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
