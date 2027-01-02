"""Days 048–049: versioned local PDF audit, review sampling, and exact-source gold evaluation."""
from __future__ import annotations
from collections import Counter,defaultdict
from pathlib import Path
from urllib.parse import urlparse
import csv,re
import fitz
from src.ingestion.commercial_intake import sha_file
from src.ingestion.commercial_release import hash_value
from src.processing.commercial_evidence import digest
from src.citations.commercial_temporal_evidence import iso_day, timestamp, utc_now
from src.citations.commercial_annotation import read_jsonl

STATUTES=("CONST_INDIA_1950","IPC_1860","EVIDENCE_ACT_1872","CRPC_1973","IT_ACT_2000","BNS_2023","BNSS_2023","BSA_2023")
TOP={"SECTION","ARTICLE"}
STRUCTURE={"PART","CHAPTER","SCHEDULE"}
CHILD={"SUBSECTION","CLAUSE","SUBCLAUSE","EXPLANATION","PROVISO","ILLUSTRATION"}
LEGAL_TYPES=TOP|CHILD
def sid(s):return "EVIDENCE_ACT_1872" if s=="IEA_1872" else s
def norm(s):return " ".join((s or "").split())
def index_unique(rows, key):
    result={}
    for r in rows:
        k=key(r)
        if k in result:raise ValueError("duplicate_key:"+str(k))
        result[k]=r
    return result
def pdf_path(root,name):
    if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.pdf",name,re.I) or ".." in name:raise ValueError("invalid_statute_filename")
    p=root/"data/raw/statutes"/name
    if p.resolve().parent!= (root/"data/raw/statutes").resolve():raise ValueError("unsafe_statute_path")
    return p

class EditionContext:
    def __init__(self,root,documents):
        self.root=root;self.docs=index_unique(documents,lambda d:sid(d["statute_id"]));self.cache={}
    def get(self,s):
        d=self.docs[s];p=pdf_path(self.root,d["file_name"]);h=sha_file(p)
        if h!=d["sha256"]:raise ValueError("statute_pdf_hash_mismatch")
        return d,p,h
    def native(self,s,page):
        if type(page) is not int or page<0:raise ValueError("invalid_page")
        d,p,h=self.get(s)
        if (s,h,page) not in self.cache:
            with fitz.open(p) as pdf:
                if pdf.is_encrypted or page>=pdf.page_count:raise ValueError("invalid_pdf_or_page")
                self.cache[s,h,page]=pdf[page].get_text("text")
            if sha_file(p)!=h:raise ValueError("statute_pdf_changed")
        return self.cache[s,h,page]
    def verify(self,s,ev):
        d,p,h=self.get(s);t=self.native(s,ev["page_index"]);a,b=ev["start_char"],ev["end_char"]
        if ev.get("pdf_sha256")!=h or ev.get("page_text_sha256")!=digest(t) or type(a) is not int or type(b) is not int or not 0<=a<b<=len(t) or t[a:b]!=ev.get("text"):
            raise ValueError("statute_evidence_mismatch")
        return ev
    def check(self):
        for s in self.docs:self.get(s)

def edition_audit(ctx,manifest,provisions,reviews=()):
    m=index_unique(manifest,lambda x:sid(x["statute_id"])); rev=index_unique(reviews,lambda x:sid(x["statute_id"]))
    groups=defaultdict(list)
    for p in provisions:
        if p.get("provision_type") in TOP:groups[sid(p["statute_id"])].append(p)
    result=[]
    for s in sorted(set(STATUTES)|set(ctx.docs)|set(m)):
        flags=[];d=ctx.docs.get(s);seen=m.get(s);r=rev.get(s);h=None;pc=None;header="";attested=False
        numbers=[int(re.match(r"\d+",str(p["number"])).group()) for p in groups[s] if re.match(r"\d+",str(p["number"]))]
        try:
            if not d or not seen:raise ValueError("missing_document_or_manifest")
            d,p,h=ctx.get(s)
            if seen["file_name"]!=d["file_name"]:raise ValueError("manifest_filename_mismatch")
            with fitz.open(p) as pdf:
                if pdf.is_encrypted or not pdf.page_count:raise ValueError("invalid_pdf")
                pc=pdf.page_count
            if sha_file(p)!=h:raise ValueError("statute_pdf_changed")
            header=ctx.native(s,0)[:4000]
            if re.search(r"\b(?:DRAFT|BILL)\b",header,re.I):flags.append("POSSIBLE_DRAFT_OR_BILL")
            if not groups[s]:flags.append("NO_PARSED_TOP_LEVEL")
            source=seen.get("source_url") or d.get("source_url")
            if not source:flags.append("SOURCE_URL_MISSING")
            if d.get("needs_review"):flags.append("INGESTION_REVIEW")
            if s=="BNSS_2023":flags.append("BNSS_NUMBERING_REQUIRES_EDITION_REVIEW")
            if r:
                if r.get("pdf_sha256")!=h:raise ValueError("edition_review_hash_mismatch")
                for k in ("reviewer","edition_label","official_source_evidence_ref","rights_evidence_ref","source_url","completeness_evidence_ref","numbering_evidence_ref","enactment_evidence_ref"):
                    if not isinstance(r.get(k),str) or not r[k].strip():raise ValueError("missing_edition_"+k)
                u=urlparse(r["source_url"])
                if u.scheme!="https" or not u.hostname or u.username or u.password:raise ValueError("invalid_source_url")
                if source and source!=r["source_url"]:raise ValueError("source_url_conflict")
                if r.get("edition_kind") not in {"ENACTED_TEXT","CONSOLIDATED_TEXT","HISTORICAL_ENACTED_TEXT"} or r.get("complete") is not True:raise ValueError("edition_not_confirmed_complete")
                if r.get("enactment_date") is not None:iso_day(r["enactment_date"])
                elif not r.get("enactment_date_unknown_reason"):raise ValueError("enactment_date_evidence_or_unknown_required")
                if r.get("observed_max_numeric")!=max(numbers,default=None) or not numbers:raise ValueError("numbering_review_mismatch")
                ctx.verify(s,r["edition_span"]);ctx.verify(s,r["numbering_span"])
                if r["edition_span"]["text"].strip()==r["numbering_span"]["text"].strip():raise ValueError("distinct_edition_numbering_evidence_required")
                if "POSSIBLE_DRAFT_OR_BILL" in flags and not r.get("draft_disposition_ref"):raise ValueError("draft_evidence_unresolved")
                if d.get("needs_review"):raise ValueError("ingestion_review_unresolved")
                # Evidence reference fields are manual attestations, not independently verified rights or status.
                attested=True
            else:flags.append("EDITION_REVIEW_REQUIRED")
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:flags.append(str(e));attested=False
        result.append(dict(statute_id=s,pdf_sha256=h,page_count=pc,observed_top_level=len(groups[s]),observed_max_numeric=max(numbers,default=None),
            edition_state="REVIEWER_ATTESTED_LOCAL_EDITION" if attested else "BLOCKED_UNVERIFIED_EDITION",flags=flags,
            edition_review=r if attested else None, numbering_review_context={"previous_diagnostic_expected_max":531,"previous_parser_expected_max":533,"observed_max":max(numbers,default=None),"note":"Earlier project diagnostics disagreed; neither is accepted as official numbering."} if s=="BNSS_2023" else None,official_edition_independently_verified=False,legal_status="NOT_DETERMINED",publication_allowed=False))
    return result

def unit_key(r):
    return (sid(r["statute_id"]),r["provision_type"],str(r["number"]),r.get("parent_provision_id"))

def partition_candidates(provisions):
    """Inventory original occurrences; never deduplicate ambiguous legal identity."""
    ids=defaultdict(list);units=defaultdict(list);legal=[];structural=[];unknown=[]
    for index,row in enumerate(provisions):
        p=row["provision_id"];kind=row["provision_type"];entry=(index,row)
        ids[p].append(entry)
        if kind in LEGAL_TYPES:
            legal.append(entry);units[unit_key(row)].append(entry)
        elif kind in STRUCTURE:structural.append(entry)
        else:unknown.append(entry)
    rejected=set();issues=[];counts=Counter()
    def occurrence(entry):
        i,r=entry
        return {"row_index":i,"provision_id":r["provision_id"],"statute_id":sid(r["statute_id"]),
                "provision_type":r["provision_type"],"number":r["number"],
                "parent_provision_id":r.get("parent_provision_id"),"part":r.get("part"),
                "chapter":r.get("chapter"),"schedule":r.get("schedule"),
                "source_start_line":r.get("source_start_line"),"source_end_line":r.get("source_end_line"),
                "candidate_sha256":hash_value(r)}
    def record(kind,key,entries):
        counts[kind]+=1
        issues.append({"issue_type":kind,"identity":key,"occurrence_count":len(entries),
                       "occurrences":[occurrence(x) for x in entries],"review_state":"PENDING",
                       "publication_allowed":False})
    for pid,entries in sorted(ids.items()):
        if len(entries)<2:continue
        if all(r["provision_type"] in STRUCTURE for _,r in entries):
            record("STRUCTURAL_ID_COLLISION",pid,entries)
        else:
            record("LEGAL_OR_MIXED_ID_COLLISION",pid,entries)
            rejected.update(i for i,r in entries if r["provision_type"] in LEGAL_TYPES)
    ambiguous_units=set()
    for unit,entries in sorted(units.items(),key=lambda x:str(x[0])):
        if len(entries)<2:continue
        ambiguous_units.add(unit)
        rejected.update(i for i,_ in entries)
        if len({r["provision_id"] for _,r in entries})>1:
            record("DUPLICATE_LEGAL_UNIT_KEY",list(unit),entries)
    ambiguous_units.update(unit_key(r) for i,r in legal if i in rejected)
    for i,row in unknown:
        record("UNCLASSIFIED_NODE_TYPE",row["provision_id"],[(i,row)])
    clean=[r for i,r in legal if i not in rejected]
    return {"eligible":clean,"ambiguous_ids":{r["provision_id"] for i,r in legal if i in rejected},
            "ambiguous_units":ambiguous_units,"identity_issues":issues,
            "identity_issue_counts":dict(counts),"input_nodes":len(provisions),
            "legal_candidate_nodes":len(legal),"structural_nodes":len(structural),
            "unclassified_nodes":len(unknown),"ambiguous_legal_nodes":len(rejected),
            "eligible_legal_nodes":len(clean)}

def sample(provisions, per_group=4):
    if not 1<=per_group<=100:raise ValueError("invalid_sample_size")
    provisions=partition_candidates(provisions)["eligible"]
    groups=defaultdict(list)
    for p in provisions:
        s=sid(p["statute_id"]);t=p["provision_type"];bucket="TOP" if t in TOP else "CHILD"
        groups[s,bucket].append(p)
    selected={}
    for (s,bucket),rows in sorted(groups.items()):
        for r in sorted(rows,key=hash_value)[:per_group]:selected[r["provision_id"]]=(r,["STRATIFIED"])
    for r in provisions:
        s=sid(r["statute_id"]);n=str(r["number"]);status=r.get("provision_status")
        if (s=="CONST_INDIA_1950" and n in {"370","385"}) or (s=="IPC_1860" and n in {"161","162","163","164","165","165A"}) or (s=="BNSS_2023" and n in {"531","532","533"}):
            selected[r["provision_id"]]=(r,["TARGETED"])
    for group,rows in groups.items():
        editorial=[r for r in rows if re.search(r"(?i)\b(?:subs\.|ins\.|omitted by|repealed by|w\.e\.f\.)",r.get("text") or "")]
        for r in sorted(editorial,key=hash_value)[:2]:selected.setdefault(r["provision_id"],(r,["EDITORIAL_FOOTNOTE_RISK"]))
        omissions=[r for r in rows if r.get("provision_status") in {"OMITTED","REPEALED"}]
        for r in sorted(omissions,key=hash_value)[:2]:selected.setdefault(r["provision_id"],(r,["OMISSION_REPEAL"]))
    return [{"statute_id":sid(r["statute_id"]),"provision_id":pid,"number":r["number"],"provision_type":r["provision_type"],
             "candidate_sha256":hash_value(r),"sample_reasons":reasons,"source_start_line":r.get("source_start_line"),
             "review_state":"GOLD_LABEL_REQUIRED"} for pid,(r,reasons) in sorted(selected.items())]

def evaluate(ctx,provisions,gold):
    inventory=partition_candidates(provisions)
    eligible=inventory["eligible"]
    by_id=index_unique(eligible,lambda p:p["provision_id"]);seen=set(); gold_units=set();out=[]
    for g in gold:
        s=sid(g["statute_id"]);pid=g.get("candidate_id")
        if not g.get("reviewer") or not g.get("evidence_ref") or not g.get("independent_reference"):
            raise ValueError("independent_gold_review_required")
        if g.get("synthetic") is not False:raise ValueError("real_gold_flag_required")
        expected=g["expected_present"]
        if type(expected) is not bool:raise ValueError("expected_present_bool")
        if not pid and not expected:raise ValueError("negative_requires_candidate")
        if pid in inventory["ambiguous_ids"]:raise ValueError("ambiguous_gold_candidate:"+str(pid))
        if g.get("provision_type") not in LEGAL_TYPES:raise ValueError("gold_provision_type_not_legal")
        if pid:
            if pid in seen:raise ValueError("duplicate_gold_candidate")
            seen.add(pid)
        d,p,h=ctx.get(s)
        if g.get("pdf_sha256")!=h:raise ValueError("gold_edition_mismatch")
        spans=g["body_spans"]
        if not spans:raise ValueError("gold_source_span_required")
        for ev in spans:ctx.verify(s,ev)
        candidate=by_id.get(pid)
        if candidate and sid(candidate["statute_id"])!=s:raise ValueError("gold_statute_mismatch")
        if pid and not candidate:raise ValueError("unknown_candidate_id")
        if candidate and g.get("candidate_sha256")!=hash_value(candidate):raise ValueError("gold_candidate_changed")
        body=norm(" ".join(ev["text"] for ev in spans))
        if expected:
            unit=(s,g["provision_type"],str(g["number"]),g.get("parent_provision_id"))
            if unit in inventory["ambiguous_units"]:raise ValueError("ambiguous_gold_unit:"+str(unit))
            if unit in gold_units:raise ValueError("duplicate_gold_unit")
            gold_units.add(unit)
            actual=[r for r in eligible if unit_key(r)==unit]
            if not candidate and len(actual)==1:candidate=actual[0]
            correct=bool(candidate and (sid(candidate["statute_id"]),candidate["provision_type"],str(candidate["number"]),candidate.get("parent_provision_id"))==unit and len(actual)==1)
            heading=g.get("heading_span")
            if heading:ctx.verify(s,heading)
            title_match=norm(candidate.get("title"))==norm(heading["text"]) if correct and heading else None
            body_match=norm(candidate.get("text"))==body if correct else False
        else:correct=False;title_match=None;body_match=None
        out.append({"statute_id":s,"candidate_id":candidate["provision_id"] if candidate else pid,"expected_present":expected,
                    "prediction_present":candidate is not None,"identity_match":correct,"heading_match":title_match,"body_exact_whitespace_normalized":body_match,
                    "review_required":not correct or title_match is False or body_match is False})
    tp=sum(x["identity_match"] for x in out); pred=sum(x["prediction_present"] for x in out); exp=sum(x["expected_present"] for x in out)
    heads=[x["heading_match"] for x in out if x["heading_match"] is not None]; bodies=[x["body_exact_whitespace_normalized"] for x in out if x["expected_present"]]
    diagnostics={k:v for k,v in inventory.items() if k not in {"eligible","ambiguous_ids","ambiguous_units"}}
    return {"status":"REVIEWED_SAMPLE_ONLY" if out else "BLOCKED_NO_GOLD_LABELS",**diagnostics,
            "publication_allowed":False,"gold_rows":len(out),"reviewed_predictions":pred,"expected_gold_units":exp,
            "sample_identity_precision":tp/pred if pred else None,"sample_identity_coverage":tp/exp if exp else None,
            "heading_exact_accuracy":sum(heads)/len(heads) if heads else None,"body_exact_accuracy":sum(bodies)/len(bodies) if bodies else None,
            "reviewed_statutes":sorted({x["statute_id"] for x in out}),"defects":[x for x in out if x["review_required"]],
            "rows":out,"note":"Manual, version-bound sample of unambiguous legal candidates only. Structural nodes and ambiguous legal rows are separately reported, never silently merged. Not full corpus precision/recall; native PDF span evidence only. No publication authorization."}
