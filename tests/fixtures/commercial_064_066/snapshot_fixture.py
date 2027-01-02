"""Fictional test corpus. Call only inside temporary directories / disposable DB schemas."""
import csv,json,hashlib
from pathlib import Path

def make(root):
    def put(path,data):
        p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    def rows(path,values):
        put(path,("".join(json.dumps(x)+"\n" for x in values)).encode())
    def manifest(path,fields,values):
        p=root/path;p.parent.mkdir(parents=True,exist_ok=True)
        with p.open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(values)
    # Fake byte fixtures validate hashing only, not PDF parsing or legal evidence.
    pdf=b"%PDF-FICTIONAL-TEST-ONLY";stat=b"%PDF-FICTIONAL-STATUTE-TEST-ONLY"
    put("data/raw/sample_cases/FICT_A.pdf",pdf)
    put("data/raw/statutes/fict.pdf",stat)
    doc={"document_id":"FICT_A","file_name":"FICT_A.pdf","source":"fixture","title":"Fictional case","sha256":hashlib.sha256(pdf).hexdigest(),"pages":1}
    manifest("data/raw/manifest_deduped.csv",["document_id","file_name","source","title"],[{k:doc[k] for k in ("document_id","file_name","source","title")}])
    put("data/processed/documents/FICT_A.json",json.dumps(doc).encode())
    manifest("data/raw/statutes/statute_manifest.csv",["statute_id","file_name"],[{"statute_id":"FICT_ACT","file_name":"fict.pdf"}])
    rows("data/processed/statute_documents.jsonl",[{"statute_id":"FICT_ACT","file_name":"fict.pdf","title":"Fictional statute","sha256":hashlib.sha256(stat).hexdigest(),"pages":1}])
    chunk={"document_id":"FICT_A","chunk_id":"C1","text":"Fictional authority."}
    rows("data/processed/legal_chunks.jsonl",[chunk,chunk,{"document_id":"FICT_A","chunk_id":"C2","text":"A"},{"document_id":"FICT_A","chunk_id":"C2","text":"B"},{"document_id":"MISSING","chunk_id":"C3","text":"orphan"}])
    with (root/"data/processed/legal_chunks.jsonl").open("a") as f:f.write("{bad json}\n")
    rows("data/processed/canonical_citation_registry.jsonl",[{"case_id":"CASE_1","canonical_name":"Fable v. Example","review_state":"REVIEWER_ATTESTED","review_ref":"fixture only"}])
    rows("data/processed/citation_treatments_resolved.jsonl",[{"document_id":"FICT_A","chunk_id":"C1","citation_text":"Fictional authority","canonical_case_id":"CASE_1","treatment_actor":"PARTY","treatment":"OVERRULED"}])
    rows("data/processed/judgment_dates.jsonl",[{"document_id":"FICT_A","decision_date":"2001-01-01","needs_review":False}])
    rows("data/processed/statute_provisions.jsonl",[
        {"statute_id":"FICT_ACT","provision_id":"P2","parent_provision_id":"P1","provision_type":"SUBSECTION","number":"1","text":"Fictional child"},
        {"statute_id":"FICT_ACT","provision_id":"P1","provision_type":"SECTION","number":"1","text":"Fictional section"},
        {"statute_id":"FICT_ACT","provision_id":"P3","parent_provision_id":"MISSING","provision_type":"CLAUSE","number":"a","text":"orphan"},
        {"statute_id":"FICT_ACT","provision_id":"STRUCT","provision_type":"CHAPTER","number":"1","text":"heading"}])
