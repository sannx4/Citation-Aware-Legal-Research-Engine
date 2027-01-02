"""Days 046–050 commands. Local audit only; no network requests or legacy rewrites."""
from __future__ import annotations
import argparse,json,csv,uuid,sys
from pathlib import Path
from collections import Counter
from src.ingestion.commercial_intake import ROOT,atomic_json,sha_file
from src.ingestion.commercial_release import state_dir
from src.citations.commercial_annotation import read_jsonl
from src.citations.commercial_temporal_evidence import ReleaseEvidence
from src.citations.commercial_temporal_ledger import load
from src.citations.commercial_temporal_benchmark import demo,evaluate as temporal_eval
from src.citations.commercial_review_queue import import_legacy,list_queue,decide
from src.statutes.commercial_statute_audit import EditionContext,edition_audit,sample,evaluate
from src.statutes.commercial_statute_linker import link_chunks,csv_adapter

def publish(root,kind,result):
    folder=state_dir(root)/"statute_validation"/kind/uuid.uuid4().hex;folder.mkdir(parents=True,exist_ok=False)
    atomic_json(folder/"report.json",result);return folder
def csv_read(p):
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def read_optional(p):return read_jsonl(p) if p else []
def run(root,a):
    cmd=a.command
    if cmd=="temporal-demo":
        r=demo(root);r["output"]=str(publish(root,cmd,r));return {k:v for k,v in r.items() if k!="rows"}
    if cmd=="temporal-benchmark":
        try:ctx=ReleaseEvidence(root,a.scope,a.release_id)
        except ValueError as e:
            if str(e)!="no_active_release":raise
            return {"status":"BLOCKED_NO_APPROVED_RELEASE","real_gold_rows_evaluated":0,"legal_status":"NOT_DETERMINED"}
        if not a.gold:return {"status":"BLOCKED_NO_GOLD_LABELS","real_gold_rows_evaluated":0}
        r=temporal_eval(ctx,load(root,ctx),read_jsonl(a.gold));ctx.check();r["output"]=str(publish(root,cmd,r));return {k:v for k,v in r.items() if k!="rows"}
    if cmd=="review-queue":
        r=import_legacy(root);rows=list_queue(root);r["issues"]=len(rows);r["states"]=dict(Counter(x["state"] for x in rows))
        return {**r,"output":str(publish(root,cmd,{**r,"rows":rows}))}
    if cmd=="review-decide":return decide(root,a.issue_id,json.loads(a.decision.read_text(encoding="utf-8-sig")))
    root_data=root/"data/processed"
    docs=root_data/"statute_documents.jsonl";provs=root_data/"statute_provisions.jsonl"
    manifest=root/"data/raw/statutes/statute_manifest.csv"
    files=[docs,provs,manifest]
    if cmd=="link-qa":files.append(root_data/"legal_chunks.jsonl")
    before={str(p):sha_file(p) for p in files}
    d=read_jsonl(docs);p=read_jsonl(provs);m=csv_read(manifest);ctx=EditionContext(root,d)
    registry=edition_audit(ctx,m,p,read_optional(getattr(a,"edition_reviews",None)))
    if cmd=="edition-audit":
        r={"statutes":len(registry),"states":dict(Counter(x["edition_state"] for x in registry)),"rows":registry,"publication_allowed":False}
    elif cmd=="parser-qa":
        labels=read_optional(a.gold);r=evaluate(ctx,p,labels);r["sample"]=sample(p,a.per_group);r["sample_count"]=len(r["sample"])
        r["edition_registry"]=registry
    else:
        rows=link_chunks(read_jsonl(files[-1]),p,{x["statute_id"]:x["edition_state"] for x in registry})
        r={"mentions":len(rows),"statuses":dict(Counter(x["status"] for x in rows)),"verified_legal_links":0,"edition_registry":registry,
            "note":"Explicit links are local identity candidates, not legal applicability or verified official editions."}
    if any(sha_file(Path(f))!=h for f,h in before.items()):raise ValueError("input_artifact_changed")
    r["input_sha256"]=before
    folder=publish(root,cmd,r)
    with (folder/"statute_edition_registry.jsonl").open("w",encoding="utf-8") as f:
        for entry in registry:f.write(json.dumps(entry,ensure_ascii=False)+"\n")
    if cmd=="parser-qa":
        with (folder/"parser_identity_issues.jsonl").open("w",encoding="utf-8") as f:
            for entry in r["identity_issues"]:f.write(json.dumps(entry,ensure_ascii=False)+"\n")
        with (folder/"parser_review_sample.jsonl").open("w",encoding="utf-8") as f:
            for entry in r["sample"]:f.write(json.dumps(entry,ensure_ascii=False)+"\n")
    if cmd=="link-qa":
        with (folder/"statute_link_candidates.jsonl").open("w",encoding="utf-8") as f:
            for row in rows:f.write(json.dumps(row,ensure_ascii=False)+"\n")
        csv_adapter(folder/"statute_link_candidates.csv",rows)
    return {**{k:v for k,v in r.items() if k not in {"rows","sample","edition_registry","defects","identity_issues","input_sha256"}},"output":str(folder)}
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=ROOT)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("temporal-demo")
    q=sub.add_parser("temporal-benchmark");q.add_argument("--scope",choices=["research","commercial"],default="research");q.add_argument("--release-id");q.add_argument("--gold",type=Path)
    sub.add_parser("review-queue")
    q=sub.add_parser("review-decide");q.add_argument("--issue-id",required=True);q.add_argument("--decision",type=Path,required=True)
    for name in ("edition-audit","parser-qa","link-qa"):
        q=sub.add_parser(name);q.add_argument("--edition-reviews",type=Path)
        if name=="parser-qa":q.add_argument("--gold",type=Path);q.add_argument("--per-group",type=int,default=4)
    a=p.parse_args(argv)
    try:print(json.dumps(run(a.root.resolve(),a),indent=2,ensure_ascii=True));return 0
    except (ValueError,KeyError,TypeError,OSError,RuntimeError) as e:print("BLOCKED / ERROR:",e,file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
