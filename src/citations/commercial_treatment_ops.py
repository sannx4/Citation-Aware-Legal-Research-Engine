"""Days 036–040 local evidence workbench. Never changes canonical or temporal legacy outputs."""
from __future__ import annotations
import argparse,json,sys,uuid
from pathlib import Path
from src.ingestion.commercial_intake import ROOT,atomic_json,sha_file
from src.ingestion.commercial_release import state_dir,current_release
from src.citations.commercial_annotation import read_jsonl
from src.citations.commercial_corpus_links import catalog,resolve,alias_graph,summary
from src.citations.commercial_citations import verify_real
from src.citations.commercial_treatment_gold import validate,evaluate,baseline,candidate

FIXTURE="tests/fixtures/commercial_036_040"
def publish(root,kind,data):
    out=state_dir(root)/"treatment_intelligence"/kind/uuid.uuid4().hex
    atomic_json(out/"report.json",data)
    return str(out)

def links(root,registry,scope,identity_reviews=None,link_reviews=None):
    rows=read_jsonl(registry);rh=sha_file(registry)
    ir=read_jsonl(identity_reviews) if identity_reviews else []
    lr=read_jsonl(link_reviews) if link_reviews else []
    try:rid,docs=catalog(root,scope,ir)
    except ValueError as exc:
        if str(exc)!="no_active_release":raise
        if ir or lr:raise ValueError("reviews_require_active_release") from exc
        # Do not open unapproved real PDFs or silently trust legacy titles.
        rid=None;docs=[]
    matched=resolve(rows,docs,lr);graph=alias_graph(rows,docs)
    result={"dataset":"REVIEWER_ATTESTED_ACTIVE_RELEASE" if rid else "LEGACY_REGISTRY_NO_APPROVED_RELEASE",
            "scope":scope,"release_id":rid,"registry_sha256":rh,"status":"AUDIT_ONLY" if rid else "BLOCKED",
            "release_documents":len(docs),"reviewed_identity_evidence":sum(len(d["identity_evidence"]) for d in docs),
            "header_candidates":sum(len(d["header_candidates"]) for d in docs),**summary(matched),
            "reporter_nodes":len(graph["nodes"]),"alias_edge_statuses":{}}
    from collections import Counter
    result["alias_edge_statuses"]=dict(Counter(e["status"] for e in graph["edges"]))
    if sha_file(registry)!=rh or rid and current_release(root,scope)[0]!=rid:raise ValueError("input_changed_during_audit")
    out=publish(root,"corpus_links",{**result,"documents":docs,"links":matched,"alias_graph":graph,
        "note":"Exact match to reviewer-attested identifiers or explicit version-bound review only. Not independent legal identity verification. No title-only exact links or transitive merges."})
    return {**result,"output":out}

def benchmark(root,gold,real=False,scope="research",split="test",check_only=False):
    rows=read_jsonl(gold);info=validate(rows,not real)
    rid=verify_real(root,rows,scope) if real else None
    result={"dataset":"REVIEWER_ATTESTED_GOLD" if real else "AUTHORED_SYNTHETIC_REGRESSION_PARTITIONS",
            "scope":scope if real else None,"release_id":rid,"gold_sha256":sha_file(gold),
            "independent_holdout_verified":False,**info}
    if not check_only:
        result.update(split=split,baseline=evaluate(rows,baseline,split),candidate=evaluate(rows,candidate,split))
    if real and current_release(root,scope)[0]!=rid:raise ValueError("active_release_changed")
    out=publish(root,"gold_check" if check_only else "benchmark",result)
    if check_only:return {**result,"output":out}
    return {**{k:v for k,v in result.items() if k not in {"baseline","candidate"}},
            "baseline":{k:v for k,v in result["baseline"].items() if k!="errors"},
            "candidate":{k:v for k,v in result["candidate"].items() if k!="errors"},"output":out}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=ROOT)
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("corpus-links");a.add_argument("--registry",type=Path);a.add_argument("--identity-reviews",type=Path);a.add_argument("--link-reviews",type=Path);a.add_argument("--scope",choices=["research","commercial"],default="research")
    for cmd in ("annotation-check","benchmark"):
        a=sub.add_parser(cmd);a.add_argument("--gold",type=Path);a.add_argument("--real",action="store_true");a.add_argument("--scope",choices=["research","commercial"],default="research")
        if cmd=="benchmark":a.add_argument("--split",choices=["train","dev","test"],default="test")
    a=p.parse_args(argv);root=a.root.resolve()
    try:
        if a.command=="corpus-links":
            r=links(root,a.registry or root/"data/processed/canonical_citation_registry.jsonl",a.scope,a.identity_reviews,a.link_reviews)
        else:
            if a.real and a.gold is None:raise ValueError("real_reviewed_gold_required")
            r=benchmark(root,a.gold or root/FIXTURE/"treatment_gold.jsonl",a.real,a.scope,getattr(a,"split","test"),a.command=="annotation-check")
        print(json.dumps(r,indent=2,ensure_ascii=True));return 0
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,ImportError) as exc:print("BLOCKED / ERROR:",exc,file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
