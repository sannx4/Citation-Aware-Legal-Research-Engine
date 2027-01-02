"""Days 041–045: proposition evidence, history, date QA, and temporal observations."""
from __future__ import annotations
import argparse,json,sys,uuid
from collections import Counter
from pathlib import Path
from src.ingestion.commercial_intake import ROOT,atomic_json,sha_file
from src.ingestion.commercial_release import state_dir
from src.citations.commercial_annotation import read_jsonl
from src.citations.commercial_temporal_evidence import ReleaseEvidence,evidence,parse_dates,normalize_review,iso_day
from src.citations.commercial_temporal_ledger import append,load,snapshot
FIXTURE="tests/fixtures/commercial_041_045/temporal_fixture.json"
def publish(root,kind,result):
    path=state_dir(root)/"temporal_intelligence"/kind/uuid.uuid4().hex/"report.json"
    atomic_json(path,result);return str(path)
def legacy_audit(rows):
    out=[];seen=set()
    for row in rows:
        did=row["document_id"]
        if not isinstance(did,str) or not did or did in seen:raise ValueError("duplicate_or_invalid_legacy_document")
        seen.add(did);reasons=[]
        if row.get("date_source")=="source_url_filename":reasons.append("URL_ONLY_REVIEW_REQUIRED")
        if row.get("source_url_agrees") is False:reasons.append("TEXT_URL_DISAGREEMENT")
        if row.get("needs_review"):reasons.append("LEGACY_REVIEW_FLAG")
        if not row.get("decision_date"):reasons.append("MISSING_DATE")
        else:
            try:iso_day(row["decision_date"])
            except ValueError:reasons.append("INVALID_OR_IMPRECISE_LEGACY_DATE")
        if not reasons:reasons.append("NATIVE_PAGE_REVIEW_REQUIRED")
        out.append({"document_id":did,"legacy_decision_date":row.get("decision_date"),"legacy_date_source":row.get("date_source"),
                    "legacy_date_precision":row.get("date_precision"),"legacy_date_label":row.get("date_label"),
                    "source_url_agrees":row.get("source_url_agrees"),"reasons":reasons,"accepted_decision_date":None})
    return {"legacy_rows":len(out),"url_only":sum("URL_ONLY_REVIEW_REQUIRED" in r["reasons"] for r in out),
            "text_url_disagreements":sum("TEXT_URL_DISAGREEMENT" in r["reasons"] for r in out),
            "accepted_dates":0,"review_reasons":dict(Counter(k for r in out for k in r["reasons"])),"rows":out}
def date_audit(root,legacy,scope,rid=None):
    h=sha_file(legacy);report=legacy_audit(read_jsonl(legacy))
    ctx=None
    try:ctx=ReleaseEvidence(root,scope,rid)
    except ValueError as e:
        if str(e)!="no_active_release":raise
    candidates=[];contradictions=[]
    if ctx:
        for did,m in ctx.members.items():
            t=ctx.native(did,0);hpdf=m["record"]["expected_sha256"]
            vals=parse_dates(t[:5000])
            for x in vals:
                ev=evidence(did,hpdf,0,t,x["start_char"],x["end_char"])
                candidates.append({**x,"evidence":ev,"status":"REVIEW_REQUIRED"})
            exact={x["date_value"] for x in vals if x["date_kind"]=="DECISION" and x["precision"]=="EXACT"}
            if len(exact)>1:contradictions.append(did)
        ctx.check()
    if sha_file(legacy)!=h:raise ValueError("legacy_file_changed")
    result={"status":"REVIEW_REQUIRED" if ctx else "BLOCKED_NO_APPROVED_RELEASE","scope":scope,"release_id":ctx.rid if ctx else None,
            "legacy_sha256":h,**report,"header_candidates":len(candidates),"header_conflict_documents":len(contradictions),
            "candidates":candidates,"conflicting_document_ids":contradictions,
            "note":"Read-only legacy audit. Labelled first-page dates are unaccepted suggestions; URL/filing/publication dates never become decision dates."}
    out=publish(root,"date_audit",result)
    return {k:v for k,v in result.items() if k not in {"rows","candidates","conflicting_document_ids"}}|{"output":out}
def treatment_candidates(root,scope,rid,did,page):
    from src.citations.commercial_treatment_scope import analyze
    ctx=ReleaseEvidence(root,scope,rid);native=ctx.native(did,page);h=ctx.members[did]["record"]["expected_sha256"]
    candidates=[]
    for row in analyze(native,did,f"native_page_{page}"):
        a=row.get("context_start",row["target_start"]);b=row.get("context_end",row["target_end"])
        if not a<=row["target_start"]<row["target_end"]<=b:a,b=row["target_start"],row["target_end"]
        candidates.append({"candidate":row,"evidence":evidence(did,h,page,native,a,b),
                           "status":"NEEDS_INDEPENDENT_REVIEW_AND_TARGET_EVIDENCE","legal_effect":"NOT_ADJUDICATED"})
    ctx.check()
    out=publish(root,"treatment_candidates",{"release_id":ctx.rid,"scope":scope,"candidates":candidates,"legal_state_updates":0})
    return {"release_id":ctx.rid,"scope":scope,"document_id":did,"page_index":page,"candidates":len(candidates),"legal_state_updates":0,"output":out}
def run_append(root,scope,rid,path):
    ctx=ReleaseEvidence(root,scope,rid);rows=read_jsonl(path);return append(root,ctx,rows)
def run_snapshot(root,scope,rid,as_of,knowledge):
    iso_day(as_of);iso_day(knowledge or as_of)
    try:ctx=ReleaseEvidence(root,scope,rid)
    except ValueError as e:
        if str(e)!="no_active_release":raise
        return {"status":"BLOCKED_NO_APPROVED_RELEASE","as_of":as_of,"knowledge_as_of":knowledge or as_of,"release_id":None,
                "observations":0,"legal_state_updates":0,"legal_status":"NOT_DETERMINED"}
    r=snapshot(load(root,ctx),as_of,knowledge,ctx.rid,ctx.manifest["created_at"])
    ctx.check();out=publish(root,"snapshots",r)
    return {**{k:v for k,v in r.items() if k not in {"observations","review_queue","decision_dates"}},
            "observations":len(r["observations"]),"review_items":len(r["review_queue"]),"decision_dates":len(r["decision_dates"]),"output":out}
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=ROOT);sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("demo")
    for name in ("date-audit","append-reviews","snapshot","treatment-candidates"):
        a=sub.add_parser(name);a.add_argument("--scope",choices=["research","commercial"],default="research");a.add_argument("--release-id")
        if name=="date-audit":a.add_argument("--legacy",type=Path)
        elif name=="append-reviews":a.add_argument("--reviews",type=Path,required=True)
        elif name=="treatment-candidates":a.add_argument("--document-id",required=True);a.add_argument("--page-index",required=True,type=int)
        else:a.add_argument("--as-of",required=True);a.add_argument("--knowledge-as-of")
    a=p.parse_args(argv);root=a.root.resolve()
    try:
        if a.command=="demo":
            from src.citations.commercial_temporal_demo import demo
            r=demo(root)
        elif a.command=="date-audit":r=date_audit(root,a.legacy or root/"data/processed/judgment_dates.jsonl",a.scope,a.release_id)
        elif a.command=="append-reviews":r=run_append(root,a.scope,a.release_id,a.reviews)
        elif a.command=="treatment-candidates":r=treatment_candidates(root,a.scope,a.release_id,a.document_id,a.page_index)
        else:r=run_snapshot(root,a.scope,a.release_id,a.as_of,a.knowledge_as_of)
        print(json.dumps(r,indent=2,ensure_ascii=True));return 0
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:print("BLOCKED / ERROR:",e,file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
