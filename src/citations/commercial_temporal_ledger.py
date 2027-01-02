"""Immutable reviewed observation ledger and conservative bitemporal snapshots."""
from __future__ import annotations
from collections import defaultdict,Counter
from contextlib import closing
import sqlite3,json
from src.ingestion.commercial_release import state_dir,hash_value,canonical
from src.citations.commercial_temporal_evidence import normalize_review,timestamp,utc_now,iso_day
DDL="""
CREATE TABLE IF NOT EXISTS observations(
 record_id TEXT PRIMARY KEY, release_id TEXT NOT NULL, scope TEXT NOT NULL,
 event_id TEXT NOT NULL, recorded_at TEXT NOT NULL, payload TEXT NOT NULL, envelope_sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS observations_release ON observations(scope,release_id,event_id);
CREATE TRIGGER IF NOT EXISTS observation_no_update BEFORE UPDATE ON observations BEGIN SELECT RAISE(ABORT,'immutable_observation'); END;
CREATE TRIGGER IF NOT EXISTS observation_no_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT,'immutable_observation'); END;
"""
def connect(root):
    p=state_dir(root)/"temporal_intelligence"/"observation_ledger.sqlite3";p.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(p,timeout=30);c.row_factory=sqlite3.Row;c.executescript(DDL);return c
def append(root,ctx,rows):
    if not rows:raise ValueError("empty_review_batch")
    normalized=[normalize_review(r,ctx) for r in rows];ctx.check()
    count=0
    with closing(connect(root)) as c,c:
        c.execute("BEGIN IMMEDIATE")
        for p in normalized:
            record_id=hash_value(p);at=utc_now();env={"record_id":record_id,"recorded_at":at,"payload":p}
            x=c.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?)",
                        (record_id,p["release_id"],p["scope"],p["event_id"],at,canonical(p),hash_value(env)))
            count+=x.rowcount
        ctx.check()
    return {"submitted":len(rows),"inserted":count,"duplicates":len(rows)-count,"release_id":ctx.rid,"scope":ctx.scope,
            "legal_state_updates":0}
def load(root,ctx):
    rows=[]
    with closing(connect(root)) as c:
        for r in c.execute("SELECT * FROM observations WHERE scope=? AND release_id=? ORDER BY event_id,record_id",(ctx.scope,ctx.rid)):
            p=json.loads(r["payload"]);env={"record_id":r["record_id"],"recorded_at":r["recorded_at"],"payload":p}
            if hash_value(p)!=r["record_id"] or hash_value(env)!=r["envelope_sha256"] or p["release_id"]!=ctx.rid or p["scope"]!=ctx.scope or p["event_id"]!=r["event_id"]:
                raise ValueError("ledger_integrity_failure")
            if timestamp(r["recorded_at"])<max(timestamp(p["source_available_at"]),timestamp(p.get("target_available_at",p["source_available_at"]))) or timestamp(r["recorded_at"])>timestamp(utc_now()):
                raise ValueError("invalid_recorded_at")
            if normalize_review(p,ctx)!=p:raise ValueError("ledger_evidence_no_longer_valid")
            rows.append(env)
    ctx.check();return rows
def signature(p):
    # Multiple independent reviewers of the same exact observation are not conflicting.
    return hash_value({k:v for k,v in p.items() if k not in {"reviewer","evidence_ref","identity_review_ref"}})
def available(env,knowledge):
    p=env["payload"]
    vals=[env["recorded_at"],p["source_available_at"]]
    if "target_available_at" in p:vals.append(p["target_available_at"])
    return max(timestamp(v).date() for v in vals)<=knowledge
def interval_status(lo,hi,cutoff):
    if lo is None or hi is None:return "DATE_UNKNOWN"
    if iso_day(lo)>cutoff:return "FUTURE"
    if iso_day(hi)>cutoff:return "DATE_RANGE_CROSSES_CUTOFF"
    return "INCLUDED"
def snapshot(envelopes,as_of,knowledge_as_of=None,release_id=None,release_at=None):
    cutoff=iso_day(as_of);knowledge=iso_day(knowledge_as_of or as_of)
    if release_at and timestamp(release_at).date()>knowledge:
        return {"status":"RELEASE_NOT_AVAILABLE_AT_KNOWLEDGE_CUTOFF","as_of":as_of,"knowledge_as_of":knowledge.isoformat(),
                "release_id":release_id,"release_created_at":release_at,"observations":[],"review_queue":[],"decision_dates":{},"counts":{},"legal_state_updates":0}
    grouped=defaultdict(list);counts=Counter();queue=[];observations=[]
    for env in envelopes:
        if not available(env,knowledge):counts["NOT_KNOWN_AT_CUTOFF"]+=1;continue
        p=env["payload"]
        if release_id is not None and p["release_id"]!=release_id:raise ValueError("mixed_release")
        grouped[p["event_id"]].append(env)
    clean=[];date_conflict_docs=set()
    for key,rows in sorted(grouped.items()):
        signatures={signature(x["payload"]) for x in rows}
        if len(signatures)>1:
            counts["CONFLICTING_OBSERVATION"]+=1
            for row in rows:
                p=row["payload"]
                if p["kind"]=="DATE":date_conflict_docs.add(p["evidence"]["document_id"])
            queue.append({"event_id":key,"reason":"CONFLICTING_OBSERVATION","variant_record_ids":[x["record_id"] for x in rows]});continue
        p=rows[0]["payload"];clean.append((p,sorted(x["record_id"] for x in rows)))
    dates=defaultdict(list);metadata=defaultdict(list)
    for p,ids in clean:
        doc=p["evidence"]["document_id"]
        if p["kind"]=="DATE" and p["date_kind"]=="DECISION":dates[doc].append(p)
        if p["kind"]=="COURT_METADATA":metadata[doc].append(p)
    date_index={}
    # Distinct evidence spans may present contradictory date ranges. An exact date
    # inside a corroborating year is compatible. Nondecision dates never substitute.
    for doc in sorted(set(dates)|date_conflict_docs):
        valid=[p for p in dates[doc] if p["date_min"] is not None]
        lo=max((p["date_min"] for p in valid),default=None);hi=min((p["date_max"] for p in valid),default=None)
        if doc in date_conflict_docs or lo and hi and lo>hi:
            date_index[doc]={"status":"DATE_CONFLICT","date_min":None,"date_max":None}
            queue.append({"document_id":doc,"reason":"DATE_CONFLICT"})
        else:
            status=interval_status(lo,hi,cutoff)
            # Never expose future exact date values in a snapshot.
            if status=="FUTURE":counts["FUTURE_DECISION"]+=1;date_index[doc]={"status":status,"date_min":None,"date_max":None}
            else:date_index[doc]={"status":status,"date_min":lo,"date_max":hi,"precision":"EXACT" if lo and lo==hi else "YEAR" if lo else "UNKNOWN"}
    for doc,items in metadata.items():
        if len({(p["court"],p["jurisdiction"],p["bench_size"]) for p in items})>1:
            queue.append({"document_id":doc,"reason":"COURT_OR_BENCH_METADATA_CONFLICT"})
    visible_dates={doc:d for doc,d in date_index.items() if d["status"]=="INCLUDED"}
    visible_metadata={}
    for doc,items in metadata.items():
        if doc not in visible_dates:continue
        variants={(p["court"],p["jurisdiction"],p["bench_size"]) for p in items}
        if len(variants)==1:
            court,jurisdiction,size=next(iter(variants))
            visible_metadata[doc]={"court":court,"jurisdiction":jurisdiction,"bench_size":size,"status":"REVIEWER_ATTESTED_NOT_RANKED"}
    history_pairs=defaultdict(set)
    for p,ids in clean:
        if p["kind"]=="HISTORY" and p["polarity"]=="AFFIRMED":
            source=p["evidence"]["document_id"];target=p["target_evidence"]["document_id"]
            if source in visible_dates and target in visible_dates:
                history_pairs[(source,target)].add((p["history_type"],p["relationship"]))
    contested={k for k,v in history_pairs.items() if len(v)>1}
    for source,target in sorted(contested):
        queue.append({"source_document_id":source,"target_document_id":target,"reason":"MULTIPLE_HISTORY_CLAIMS_REVIEW"})
    for p,ids in clean:
        doc=p["evidence"]["document_id"];d=date_index.get(doc,{"status":"DATE_UNKNOWN"})
        # Date and metadata are inputs, not precedence events. Keep nondecision roles distinct.
        if p["kind"] not in {"TREATMENT","HISTORY"}:continue
        target=p["target_evidence"]["document_id"];t=date_index.get(target,{"status":"DATE_UNKNOWN"})
        reason=None
        if d["status"]!="INCLUDED":reason="SOURCE_"+d["status"]
        elif t["status"]!="INCLUDED":reason="TARGET_"+t["status"]
        elif t["date_min"]>d["date_max"]:reason="TARGET_DECISION_AFTER_SOURCE"
        elif t["date_max"]>d["date_min"]:reason="SOURCE_TARGET_CHRONOLOGY_UNCERTAIN"
        if reason:
            counts[reason]+=1
            # Future or uncertain records are excluded; do not expose the event text or IDs.
            continue
        observations.append({"record_ids":ids,"observation":p,"source_decision_date":d,"target_decision_date":t,
                             "history_review_required":p["kind"]=="HISTORY" and (doc,target) in contested,
                             "status":"OBSERVED_CLAIM_ONLY","legal_effect":"NOT_ADJUDICATED"})
        counts["INCLUDED_OBSERVATIONS"]+=1
    return {"status":"OBSERVATION_SNAPSHOT_ONLY","as_of":as_of,"knowledge_as_of":knowledge.isoformat(),
            "release_id":release_id,"release_created_at":release_at,"decision_dates":visible_dates,
            "observations":observations,"court_metadata":visible_metadata,"review_queue":queue,"counts":dict(counts),"legal_state_updates":0,
            "legal_status":"NOT_DETERMINED","note":"UTC end-of-day knowledge cutoff; exact and range date bounds; no validity or hierarchy inference. Explicit release selection is not historical activation reconstruction."}
