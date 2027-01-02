"""Days 031–035 citation research workbench; never overwrites legacy citation outputs."""
from __future__ import annotations
import argparse,json,sys,uuid
from pathlib import Path
from collections import Counter
import fitz
from src.ingestion.commercial_intake import ROOT,atomic_json,sha_file
from src.ingestion.commercial_release import state_dir,current_release,verify_member
from src.ingestion.commercial_page_ocr import read_pdf
from src.processing.commercial_evidence import version_id
from src.citations.commercial_span_detector import detect,group_mentions,sha,VERSION
from src.citations.commercial_annotation import read_jsonl,validate_dataset,agreement,evaluate,baseline_predict
from src.citations.commercial_shortforms import resolve_shortforms
from src.citations.commercial_identity import audit_groups,pair_report

FIXTURE="tests/fixtures/commercial_031_035"
def verify_real(root,rows,scope):
    """Real annotation excerpts must round-trip to currently permitted local PDF bytes."""
    rid,release=current_release(root,scope)
    members={m["record"]["document_id"]:m for m in release["members"]}
    for d in rows:
        m=members.get(d["document_id"])
        if not m:raise ValueError("gold_document_not_in_active_release")
        r=m["record"];h=r["expected_sha256"]
        if d["pdf_sha256"]!=h or d["document_version_id"]!=version_id(r["document_id"],h):
            raise ValueError("gold_document_version_mismatch")
        p=verify_member(root,m,scope,historical=True)
        data,_=read_pdf(p,h)
        with fitz.open(stream=data,filetype="pdf") as pdf:
            i=d["page_index"];a=d.get("page_start_char")
            if type(i) is not int or not 0<=i<pdf.page_count or type(a) is not int or a<0:raise ValueError("invalid_gold_location")
            native=pdf[i].get_text("text")
            if native[a:a+len(d["text"])]!=d["text"]:raise ValueError("gold_text_does_not_round_trip")
    if current_release(root,scope)[0]!=rid:raise ValueError("active_release_changed")
    return rid

def gold_workbench(root,gold,split="test",real=False,scope="research"):
    rows=read_jsonl(gold);distribution=validate_dataset(rows,not real)
    rid=verify_real(root,rows,scope) if real else None
    from src.citations import citation_treatment as base
    if getattr(base,"DETECTOR_VERSION",None)!="1.6.0":raise ValueError("baseline_v1_6_required")
    older=evaluate(rows,baseline_predict,split);newer=evaluate(rows,detect,split)
    result={"dataset":"REVIEWER_ATTESTED_GOLD" if real else "AUTHORED_SYNTHETIC_REGRESSION_PARTITIONS",
            "independent_holdout_verified":False,"scope":scope if real else None,"release_id":rid,
            "gold_sha256":sha_file(Path(gold)),"split_counts":distribution,"reviewer_agreement":agreement(rows),
            "baseline_version":base.DETECTOR_VERSION,"baseline_code_sha256":sha_file(Path(base.__file__)),
            "candidate_version":VERSION,"baseline":older,"candidate":newer,
            "note":"Offline span comparison only. Synthetic test partition was authored in the same development package, so not independently held out. No verified legal identities or treatment predictions."}
    out=state_dir(root)/"citation_intelligence/benchmarks"/uuid.uuid4().hex
    atomic_json(out/"span_benchmark.json",result)
    return {"dataset":result["dataset"],"output":str(out),"split_counts":distribution,"evaluated_split":split,
            "documents":newer["documents"],"baseline":older["overall"],"candidate":newer["overall"],
            "baseline_strata":older["strata"],"candidate_strata":newer["strata"],
            "reviewer_agreement":result["reviewer_agreement"]["status"],"independent_holdout_verified":False}
def short_demo(root):
    scenarios=[
        ("unique","Fable v. Parable, (2020) 2 SCC 123. Ibid.","ANTECEDENT_CANDIDATE"),
        ("multiple","Fable v. Parable, (2020) 2 SCC 123; Story v. Example, AIR 2020 SC 100. Ibid.","ABSTAIN"),
        ("paragraph","Fable v. Parable.\n\nThe aforesaid decision applies.","ABSTAIN"),
        ("quote","Fable v. Parable. “Ibid.”","ABSTAIN"),
        ("after_quote","“Fable v. Parable.” Ibid.","ABSTAIN"),
        ("none","The aforesaid decision is not identified.","ABSTAIN"),
    ]
    details=[]
    for name,text,expected in scenarios:
        spans=detect(text,name);groups=group_mentions(text,spans);refs=resolve_shortforms(text,groups,name)
        details.append({"scenario":name,"text":text,"expected":expected,"references":refs,
                        "passed":len(refs)==1 and refs[0]["status"]==expected})
    out=state_dir(root)/"citation_intelligence/shortforms"/uuid.uuid4().hex
    atomic_json(out/"shortform_report.json",{"dataset":"SYNTHETIC_FIXTURES","details":details})
    return {"dataset":"SYNTHETIC_FIXTURES","scenarios":len(details),"passed":sum(x["passed"] for x in details),
            "resolved_antecedents":sum(r["status"]=="ANTECEDENT_CANDIDATE" for d in details for r in d["references"]),
            "verified_target_case_ids":0,"output":str(out)}
def identity_demo(root):
    path=root/FIXTURE/"identity_gold.json"
    d=json.loads(path.read_text(encoding="utf-8"))
    if d.get("synthetic") is not True:raise ValueError("synthetic_fixture_required")
    rows=audit_groups(d["groups"]);r=pair_report(rows,d["pairs"])
    out=state_dir(root)/"citation_intelligence/identity"/uuid.uuid4().hex
    atomic_json(out/"identity_audit.json",{"dataset":"SYNTHETIC_FIXTURE","groups":rows,"metrics":r,"fixture_sha256":sha_file(path)})
    return {"dataset":"SYNTHETIC_FIXTURE","statuses":dict(Counter(x["status"] for x in rows)),**r,
            "verified_target_case_ids":0,"output":str(out)}
def legacy_audit(root,path):
    """Audit the registry as a legacy input without promoting or changing ANY IDs."""
    rows=read_jsonl(path);groups=[];rejected=[]
    for row in rows:
        gid=row.get("case_id")
        if not isinstance(gid,str) or not gid:raise ValueError("legacy_case_id_missing")
        # The legacy names may be malformed; review is explicit.
        group={"group_id":gid,"case_name":row.get("canonical_name"),"reporters":row.get("reporter_citations",[])}
        try:audit_groups([group])
        except (ValueError,TypeError,AttributeError) as exc:rejected.append({"case_id":gid,"reason":str(exc)});continue
        groups.append(group)
    audit=audit_groups(groups)
    result={"dataset":"LEGACY_REGISTRY_UNVERIFIED","input_sha256":sha_file(path),"input_authorities":len(rows),
            "audited":len(audit),"unsupported_rows":rejected,"existing_needs_review":sum(bool(x.get("needs_review")) for x in rows),
            "statuses":dict(Counter(x["status"] for x in audit)),"verified_target_case_ids":0,"rows":audit,
            "note":"Read-only audit; no old IDs removed, linked or promoted. Unsupported reporters are review items."}
    out=state_dir(root)/"citation_intelligence/legacy_audit"/uuid.uuid4().hex
    atomic_json(out/"legacy_identity_audit.json",result)
    return {k:v for k,v in result.items() if k not in {"rows","unsupported_rows"}}|{"unsupported_count":len(rejected),"output":str(out)}
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",type=Path,default=ROOT)
    sub=p.add_subparsers(dest="command",required=True)
    for name in ("annotation-check","benchmark"):
        a=sub.add_parser(name);a.add_argument("--gold",type=Path);a.add_argument("--real",action="store_true")
        a.add_argument("--scope",choices=["research","commercial"],default="research")
        if name=="benchmark":a.add_argument("--split",choices=["train","dev","test"],default="test")
    sub.add_parser("shortforms");sub.add_parser("identity-audit")
    a=sub.add_parser("legacy-audit");a.add_argument("--registry",type=Path)
    sub.add_parser("demo")
    a=p.parse_args(argv);root=a.root.resolve()
    try:
        if a.command in {"annotation-check","benchmark"}:
            if a.real and a.gold is None:raise ValueError("reviewed_real_gold_path_required")
            path=a.gold or root/FIXTURE/"citation_gold.jsonl"
            if a.command=="benchmark":r=gold_workbench(root,path,a.split,a.real,a.scope)
            else:
                rows=read_jsonl(path);splits=validate_dataset(rows,not a.real)
                rid=verify_real(root,rows,a.scope) if a.real else None
                r={"schema_valid":True,"dataset":"REVIEWER_ATTESTED_GOLD" if a.real else "SYNTHETIC_FIXTURE",
                   "splits":splits,"release_id":rid,"reviewer_agreement":agreement(rows)}
                atomic_json(state_dir(root)/"citation_intelligence/annotation_check.json",r)
        elif a.command=="shortforms":r=short_demo(root)
        elif a.command=="identity-audit":r=identity_demo(root)
        elif a.command=="legacy-audit":r=legacy_audit(root,a.registry or root/"data/processed/canonical_citation_registry.jsonl")
        else:r={"development_benchmark":gold_workbench(root,root/FIXTURE/"citation_gold.jsonl","dev"),
                "test_partition_benchmark":gold_workbench(root,root/FIXTURE/"citation_gold.jsonl","test"),
                "shortforms":short_demo(root),"identity":identity_demo(root)}
        print(json.dumps(r,indent=2,ensure_ascii=True));return 0
    except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError,AttributeError) as exc:
        print("BLOCKED / ERROR:",exc,file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
