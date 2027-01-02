"""Days 051–059 CLI: read-only legacy inputs; separate commercial history store."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import argparse
import json
import sys
import fitz

from src.ingestion.commercial_intake import ROOT, sha_file, atomic_json
from src.citations.commercial_annotation import read_jsonl
from src.statutes.commercial_statute_audit import EditionContext, edition_audit, pdf_path
from src.processing.commercial_evidence import digest
from src.statutes.commercial_statute_ops import publish, csv_read
from src.statutes.commercial_provision_resolution import Hierarchy, traverse
from src.statutes.commercial_statute_linker import csv_adapter
from src.statutes.commercial_statute_history import Store
from src.statutes.commercial_statute_comparison import PAIRS, crosswalk_candidates, mapping_report, compare, transition_query

def write_jsonl(path,rows):
    with path.open("x",encoding="utf-8",newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")

def inputs(root,edition_reviews=None,*,chunks=False):
    p=root/"data/processed"
    paths=[p/"statute_documents.jsonl",p/"statute_provisions.jsonl",root/"data/raw/statutes/statute_manifest.csv"]
    if chunks:paths.append(p/"legal_chunks.jsonl")
    if edition_reviews:paths.append(edition_reviews)
    before={x:sha_file(x) for x in paths}
    docs,provisions=read_jsonl(paths[0]),read_jsonl(paths[1])
    ctx=EditionContext(root,docs)
    editions=edition_audit(ctx,csv_read(paths[2]),provisions,read_jsonl(edition_reviews) if edition_reviews else ())
    return before,ctx,Hierarchy(provisions,editions)

def check(before,ctx,h):
    if any(sha_file(p)!=h for p,h in before.items()):
        raise ValueError("input_artifact_changed")
    # Hashes observed by the edition audit must still match the source bytes.
    for s,edition in h.editions.items():
        if edition.get("pdf_sha256"):
            if ctx.get(s)[2]!=edition["pdf_sha256"]:
                raise ValueError("statute_pdf_changed_during_analysis")

def load_batch(path):
    if path.suffix.lower()==".jsonl":
        return read_jsonl(path)
    value=json.loads(path.read_text(encoding="utf-8-sig"))
    return value if isinstance(value,list) else [value]

def run(root,a):
    cmd=a.command
    if cmd=="source-page":
        path=pdf_path(root,a.file_name)
        h=sha_file(path)
        with fitz.open(path) as pdf:
            if pdf.is_encrypted or not 0<=a.page_index<pdf.page_count:
                raise ValueError("invalid_page_or_pdf")
            native=pdf[a.page_index].get_text("text")
        if sha_file(path)!=h:
            raise ValueError("pdf_changed_during_read")
        start=a.start_char if a.start_char is not None else 0
        end=a.end_char if a.end_char is not None else len(native)
        if not 0<=start<=end<=len(native):
            raise ValueError("invalid_page_span")
        span={"pdf_sha256":h,"page_index":a.page_index,"page_text_sha256":digest(native),
              "start_char":start,"end_char":end,"text":native[start:end]}
        return {"file_name":a.file_name,"page_characters":len(native),"span":span,
                "status":"LOCAL_NATIVE_TEXT_ONLY","publication_allowed":False}
    if cmd=="demo":
        from src.statutes.commercial_statute_history_demo import demo
        r=demo()
        folder=publish(root,"history-demo",r)
        return {**r,"output":str(folder)}
    if cmd in {"nested-qa","graph","crosswalk-candidates"}:
        before,ctx,h=inputs(root,a.edition_reviews,chunks=cmd=="nested-qa")
        editions=list(h.editions.values())
        r={"dataset":"LOCAL_LEGACY_CANDIDATES","verified_legal_links":0,"publication_allowed":False,
           "edition_states":dict(Counter(x["edition_state"] for x in editions)),
           "input_sha256":{str(p):v for p,v in before.items()}}
        if cmd=="nested-qa":
            rows=list(h.link_chunks(read_jsonl(root/"data/processed/legal_chunks.jsonl")))
            r.update(mentions=len(rows),statuses=dict(Counter(x["status"] for x in rows)),
                     complete_local_matches=sum(x["complete_match"] for x in rows),
                     nested_matches=sum(x["status"]=="EXACT_LOCAL_NESTED_MATCH" for x in rows))
        elif cmd=="graph":
            rows=list(h.graph())
            r.update(references=len(rows),statuses=dict(Counter(x["edge_status"] for x in rows)),
                     self_edges=sum(x["target"] is not None and x["source"]["candidate_version_id"]==x["target"]["candidate_version_id"] for x in rows))
            if a.source_version_id:
                r["traversal"]=traverse(rows,a.source_version_id,a.max_depth,a.max_nodes)
        else:
            rows=[g for pair in PAIRS for g in crosswalk_candidates(h,pair,a.top_k)]
            r.update(source_provisions=len(rows),candidate_pairs=sum(len(x["candidates"]) for x in rows),
                     per_pair={old+"->"+new:sum(len(x["candidates"]) for x in rows if x["old_key"].startswith(old+":")) for old,new in PAIRS},
                     mapping_qa=mapping_report(Store(root),rows))
        check(before,ctx,h)
        folder=publish(root,cmd,r)
        filename={"nested-qa":"nested_link_candidates.jsonl","graph":"statute_reference_edges.jsonl",
                  "crosswalk-candidates":"statute_crosswalk_candidates.jsonl"}[cmd]
        write_jsonl(folder/filename,rows)
        write_jsonl(folder/"statute_edition_registry.jsonl",editions)
        if cmd=="nested-qa":
            csv_adapter(folder/"nested_link_candidates.csv",rows)
        if cmd=="crosswalk-candidates":
            for old,new in PAIRS:
                write_jsonl(folder/(old+"__"+new+".jsonl"),(g for g in rows if g["old_key"].startswith(old+":")))
        return {**{k:v for k,v in r.items() if k!="input_sha256"},"output":str(folder)}
    store=Store(root)
    if cmd=="import":
        rows=store.add(a.kind,load_batch(a.file))
        r={"kind":a.kind,"records":len(rows),"record_ids":[x["record_id"] for x in rows],
           "status":"REVIEWER_ATTESTED_LOCAL_RECORDS","publication_allowed":False}
        folder=publish(root,"history-import",r)
        write_jsonl(folder/"records.jsonl",rows)
        return {**r,"output":str(folder)}
    if cmd=="history-qa":
        r=store.interval_qa()
        r["record_counts"]={k:len(store.list(k)) for k in ("SOURCE","EVENT","VERSION","TRANSITION","CROSSWALK","GOLD","INTERPRETATION")}
        r["legal_applicability"]="NOT_DETERMINED"
    elif cmd=="history-export":
        rows=store.list(a.kind)
        r={"kind":a.kind,"records":len(rows),"publication_allowed":False}
        folder=publish(root,cmd,r)
        write_jsonl(folder/"records.jsonl",rows)
        return {**r,"output":str(folder)}
    elif cmd=="as-of":
        r=store.as_of(a.provision_key,a.as_of,a.knowledge_as_of)
    elif cmd=="compare":
        r=compare(store,a.left_key,a.right_key,a.left_date,a.right_date,a.knowledge_as_of,a.scope)
    elif cmd=="transition":
        r=transition_query(store,a.old,a.new,json.loads(a.facts.read_text(encoding="utf-8-sig")),a.knowledge_as_of)
    else:
        raise ValueError("unknown_command")
    return {**r,"output":str(publish(root,cmd,r))}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT)
    sub=p.add_subparsers(dest="command",required=True)
    for name in ("nested-qa","graph","crosswalk-candidates"):
        q=sub.add_parser(name);q.add_argument("--edition-reviews",type=Path)
        if name=="graph":
            q.add_argument("--source-version-id");q.add_argument("--max-depth",type=int,default=4);q.add_argument("--max-nodes",type=int,default=1000)
        if name=="crosswalk-candidates":q.add_argument("--top-k",type=int,default=5)
    q=sub.add_parser("source-page");q.add_argument("--file-name",required=True);q.add_argument("--page-index",type=int,required=True)
    q.add_argument("--start-char",type=int);q.add_argument("--end-char",type=int)
    sub.add_parser("demo")
    sub.add_parser("history-qa")
    kinds=["SOURCE","EVENT","VERSION","TRANSITION","CROSSWALK","GOLD","INTERPRETATION"]
    q=sub.add_parser("import");q.add_argument("--kind",choices=kinds,required=True);q.add_argument("--file",type=Path,required=True)
    q=sub.add_parser("history-export");q.add_argument("--kind",choices=kinds,required=True)
    q=sub.add_parser("as-of");q.add_argument("--provision-key",required=True);q.add_argument("--as-of",required=True);q.add_argument("--knowledge-as-of",required=True)
    q=sub.add_parser("compare");q.add_argument("--left-key",required=True);q.add_argument("--right-key",required=True)
    q.add_argument("--left-date",required=True);q.add_argument("--right-date",required=True)
    q.add_argument("--knowledge-as-of",required=True);q.add_argument("--scope",choices=["research","commercial"],default="research")
    q=sub.add_parser("transition");q.add_argument("--old",required=True);q.add_argument("--new",required=True)
    q.add_argument("--facts",type=Path,required=True);q.add_argument("--knowledge-as-of",required=True)
    a=p.parse_args(argv)
    try:
        print(json.dumps(run(a.root.resolve(),a),indent=2,ensure_ascii=True,allow_nan=False))
        return 0
    except (ValueError,KeyError,TypeError,OSError,RuntimeError) as e:
        print("BLOCKED / ERROR:",e,file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
