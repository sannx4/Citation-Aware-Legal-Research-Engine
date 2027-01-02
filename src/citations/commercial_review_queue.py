"""Day 047: immutable issue and decision contract. Review decisions do not edit source artifacts."""
from __future__ import annotations
from contextlib import closing
from pathlib import Path
import sqlite3,json
from src.ingestion.commercial_release import state_dir,hash_value,canonical
from src.ingestion.commercial_intake import sha_file
from src.citations.commercial_temporal_evidence import utc_now
from src.citations.commercial_annotation import read_jsonl

DDL="""
CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY, issue_id TEXT NOT NULL REFERENCES issues(id), seq INTEGER NOT NULL,
 previous_id TEXT, payload TEXT NOT NULL, UNIQUE(issue_id,seq));
CREATE TRIGGER IF NOT EXISTS issues_no_update BEFORE UPDATE ON issues BEGIN SELECT RAISE(ABORT,'immutable_issue'); END;
CREATE TRIGGER IF NOT EXISTS issues_no_delete BEFORE DELETE ON issues BEGIN SELECT RAISE(ABORT,'immutable_issue'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_update BEFORE UPDATE ON decisions BEGIN SELECT RAISE(ABORT,'immutable_decision'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT,'immutable_decision'); END;
"""
def connect(root):
    p=state_dir(root)/"review"/"review.sqlite3";p.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(p,timeout=30);c.row_factory=sqlite3.Row;c.execute("PRAGMA foreign_keys=ON");c.executescript(DDL);return c
def issue(kind, artifact, fingerprint, index, row, reasons):
    return {"schema_version":1,"kind":kind,"artifact":artifact,"artifact_sha256":fingerprint,
            "row_index":index,"row_sha256":hash_value(row),"document_id":row.get("document_id"),
            "case_id":row.get("case_id"),"reasons":sorted(set(reasons)),"source_state":"UNVERIFIED"}
def import_legacy(root):
    specs=[("AUTHORITY_ID","canonical_citation_registry.jsonl"),("DECISION_DATE","judgment_dates.jsonl"),
           ("TREATMENT_CLAIM","citation_treatments_resolved.jsonl")]
    items=[]; missing=[]
    for kind,name in specs:
        path=root/"data/processed"/name
        if not path.is_file():missing.append(name);continue
        h=sha_file(path);rows=read_jsonl(path)
        for i,r in enumerate(rows):
            reasons=[]
            if kind=="AUTHORITY_ID" and (r.get("needs_review") or not r.get("canonical_name")):reasons=["AUTHORITY_UNCERTAIN"]
            if kind=="DECISION_DATE":
                if r.get("date_source")=="source_url_filename":reasons.append("URL_ONLY")
                if r.get("source_url_agrees") is False:reasons.append("DATE_CONFLICT")
                if r.get("needs_review"):reasons.append("LEGACY_REVIEW")
                if not r.get("decision_date"):reasons.append("MISSING_DATE")
            if kind=="TREATMENT_CLAIM" and (r.get("treatment") not in {None,"REFERRED_TO","UNKNOWN"} or r.get("needs_review")):
                reasons=["REVIEW_TREATMENT_AND_ACTOR"]
            if reasons:items.append(issue(kind,"data/processed/"+name,h,i,r,reasons))
        if sha_file(path)!=h:raise ValueError("legacy_artifact_changed")
    return {"added":add_issues(root,items),"candidates":len(items),"missing_artifacts":missing}
def add_issues(root,items):
    count=0
    with closing(connect(root)) as c,c:
        c.execute("BEGIN IMMEDIATE")
        for p in items:
            if p.get("schema_version")!=1 or not p.get("reasons") or p.get("source_state")!="UNVERIFIED":raise ValueError("invalid_issue")
            count+=c.execute("INSERT OR IGNORE INTO issues VALUES(?,?)",(hash_value(p),canonical(p))).rowcount
    return count
def history(c,iid):
    prev=None;result=[]
    for r in c.execute("SELECT * FROM decisions WHERE issue_id=? ORDER BY seq",(iid,)):
        p=json.loads(r["payload"])
        if hash_value(p)!=r["id"] or r["seq"]!=len(result)+1 or p["sequence"]!=r["seq"] or p["issue_id"]!=iid or p["previous_id"]!=prev or r["previous_id"]!=prev:raise ValueError("decision_integrity_failure")
        prev=r["id"];result.append({"decision_id":prev,**p})
    return result
def decide(root,iid,request):
    for k in ("reviewer","evidence_ref","notes"):
        if not isinstance(request.get(k),str) or not request[k].strip():raise ValueError("missing_"+k)
    if request.get("action") not in {"PROPOSE_CORRECTION","REJECT_CANDIDATE","DEFER","REOPEN","CONFIRM_OBSERVATION"}:raise ValueError("invalid_action")
    if "previous_id" not in request:raise ValueError("expected_previous_id_required")
    with closing(connect(root)) as c,c:
        c.execute("BEGIN IMMEDIATE")
        rec=c.execute("SELECT * FROM issues WHERE id=?",(iid,)).fetchone()
        if rec is None or hash_value(json.loads(rec["payload"]))!=iid:raise ValueError("invalid_issue_id")
        h=history(c,iid);prev=h[-1]["decision_id"] if h else None
        if prev!=request["previous_id"]:raise ValueError("stale_review_decision")
        p={"schema_version":1,"issue_id":iid,"sequence":len(h)+1,"previous_id":prev,"recorded_at":utc_now(),
           **{k:request[k] for k in ("reviewer","evidence_ref","notes","action")},
           "proposed_values":request.get("proposed_values"),"source_mutated":False,"publication_allowed":False}
        did=hash_value(p)
        c.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",(did,iid,p["sequence"],prev,canonical(p)))
    return {"decision_id":did,**p}
def list_queue(root):
    out=[]
    with closing(connect(root)) as c:
        for row in c.execute("SELECT * FROM issues ORDER BY id"):
            p=json.loads(row["payload"]);iid=row["id"]
            if hash_value(p)!=iid:raise ValueError("issue_integrity_failure")
            h=history(c,iid);last=h[-1] if h else None
            # Even confirmed/rejected legacy observations require separate evidence application.
            out.append({"issue_id":iid,**p,"state":"PENDING" if not last or last["action"] in {"DEFER","REOPEN"} else "REVIEW_RECORDED_NOT_APPLIED",
                        "latest_decision_id":last["decision_id"] if last else None,"history":h,"publication_allowed":False})
    return out
