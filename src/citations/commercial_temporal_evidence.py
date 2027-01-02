"""Bounded evidence and reviewer-attested observations, never legal status decisions."""
from __future__ import annotations
from datetime import date,datetime,timezone
from collections import defaultdict
import re
import fitz
from src.ingestion.commercial_release import load_release,current_release,verify_member,hash_value
from src.ingestion.commercial_page_ocr import read_pdf
from src.processing.commercial_evidence import version_id,digest
from src.citations.commercial_corpus_links import required_text

SCHEMA_VERSION=1
DATE_KINDS={"DECISION","ORDER","RESERVED","FILING","PUBLICATION","UNKNOWN"}
ACTORS={"COURT","PARTY","QUOTED_AUTHORITY","UNKNOWN"}
TREATMENTS={"REFERRED_TO","FOLLOWED","RELIED_ON","APPROVED","DISTINGUISHED","DOUBTED","OVERRULED","DISAPPROVED","UNKNOWN"}
POLARITIES={"AFFIRMED","NEGATED","CONDITIONAL","UNCERTAIN","NONE"}
HISTORY={"APPEALED","AFFIRMED","REVERSED","REMANDED","VACATED","MODIFIED","REVIEWED","DISMISSED","UNKNOWN"}
RELATIONSHIPS={"SAME_COURT","APPELLATE_RELATIONSHIP","COORDINATE_BENCH","LARGER_BENCH","OTHER","UNKNOWN"}
DATE_RX=re.compile(r"(?<!\d)(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s*,?\s*\d{4})(?!\d)",re.I)
LABELS=[
 ("DECISION",r"date\s+of\s+(?:decision|judg[me]+nt)|decided\s+on|pronounced\s+on|judgment\s+date|date\s+of\s+pronouncement"),
 ("ORDER",r"date\s+of\s+order|order\s+dated|order\s+date"),
 ("RESERVED",r"reserved\s+on|date\s+of\s+reservation"),
 ("FILING",r"filed\s+on|filing\s+date|date\s+of\s+filing"),
 ("PUBLICATION",r"published\s+on|publication\s+date|uploaded\s+on")]
LABEL_RX=re.compile(r"\b(?:"+ "|".join(f"(?P<{k}>{p})" for k,p in LABELS)+r")\s*[:.\-]?\s*",re.I)
YEAR_RX=re.compile(r"\b(?:decision|judgment)\s+year\s*[:\-]?\s*(\d{4})\b",re.I)
MONTHS={m.lower():i for i,m in enumerate(("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"),1)}
def iso_day(s):
    if not isinstance(s,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",s):raise ValueError("invalid_iso_day")
    return date.fromisoformat(s)
def timestamp(s):
    if not isinstance(s,str):raise ValueError("timestamp_required")
    d=datetime.fromisoformat(s.replace("Z","+00:00"))
    if d.tzinfo is None:raise ValueError("timezone_required")
    return d.astimezone(timezone.utc)
def utc_now():return datetime.now(timezone.utc).isoformat()
def parse_day(s):
    s=s.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}",s):return iso_day(s).isoformat()
    if re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{4}",s):
        d,m,y=map(int,re.split(r"[./-]",s));return date(y,m,d).isoformat()
    m=re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?\s*,?\s*(\d{4})",s,re.I)
    if m and m[2][:3].lower() in MONTHS:return date(int(m[3]),MONTHS[m[2][:3].lower()],int(m[1])).isoformat()
    raise ValueError("unsupported_date_format")
def date_range(precision,value):
    if precision=="UNKNOWN":
        if value is not None:raise ValueError("unknown_date_must_be_null")
        return None,None
    if precision=="EXACT":
        d=iso_day(value).isoformat();return d,d
    if precision=="YEAR":
        if not isinstance(value,str) or not re.fullmatch(r"[1-9]\d{3}",value):raise ValueError("invalid_year")
        return date(int(value),1,1).isoformat(),date(int(value),12,31).isoformat()
    raise ValueError("invalid_date_precision")
def parse_dates(text):
    out=[]
    for m in LABEL_RX.finditer(text):
        d=DATE_RX.match(text,m.end())
        if not d:continue
        try:v=parse_day(d.group())
        except ValueError:continue
        out.append({"date_kind":m.lastgroup,"precision":"EXACT","date_value":v,
                    "start_char":m.start(),"end_char":d.end(),"text":text[m.start():d.end()]})
    for m in YEAR_RX.finditer(text):
        try:date_range("YEAR",m[1])
        except ValueError:continue
        out.append({"date_kind":"DECISION","precision":"YEAR","date_value":m[1],
                    "start_char":m.start(),"end_char":m.end(),"text":m.group()})
    return sorted(out,key=lambda d:d["start_char"])
def evidence(did,h,page_index,native,a,b):
    if type(a) is not int or type(b) is not int or not 0<=a<b<=len(native):raise ValueError("invalid_evidence_bounds")
    return {"document_id":did,"document_version_id":version_id(did,h),"pdf_sha256":h,"page_index":page_index,
            "page_text_sha256":digest(native),"start_char":a,"end_char":b,"text":native[a:b]}
def span_key(ev):return [ev["document_version_id"],ev["page_index"],ev["start_char"],ev["end_char"]]
class ReleaseEvidence:
    """Reopen only currently permitted release documents. Cache native pages for one run."""
    def __init__(self,root,scope,rid=None):
        self.root=root;self.scope=scope;self.active=rid is None
        self.rid,self.manifest=current_release(root,scope) if rid is None else (rid,load_release(root,rid,scope))
        self.members={m["record"]["document_id"]:m for m in self.manifest["members"]};self.pages={}
    def native(self,did,i):
        if did not in self.members:raise ValueError("document_not_in_release")
        if type(i) is not int or i<0:raise ValueError("invalid_page_index")
        if (did,i) not in self.pages:
            m=self.members[did];h=m["record"]["expected_sha256"]
            p=verify_member(self.root,m,self.scope,historical=True);data,_=read_pdf(p,h)
            with fitz.open(stream=data,filetype="pdf") as pdf:
                if i>=pdf.page_count:raise ValueError("invalid_page_index")
                self.pages[did,i]=pdf[i].get_text("text")
        return self.pages[did,i]
    def verify(self,ev):
        if not isinstance(ev,dict):raise ValueError("span_required")
        did=ev["document_id"];i=ev["page_index"];t=self.native(did,i);h=self.members[did]["record"]["expected_sha256"]
        actual=evidence(did,h,i,t,ev["start_char"],ev["end_char"])
        if any(actual[k]!=ev.get(k) for k in actual):raise ValueError("native_evidence_mismatch")
        return actual
    def availability(self,did):
        m=self.members[did]
        return max(timestamp(self.manifest["created_at"]),timestamp(m["source_observed_at"]),timestamp(m["acquired_at"])).isoformat()
    def check(self):
        if self.active:
            if current_release(self.root,self.scope)[0]!=self.rid:raise ValueError("active_release_changed")
        else:load_release(self.root,self.rid,self.scope)
def nested(ev,key):
    r=ev[key]
    if not isinstance(r,dict):raise ValueError("nested_span_required")
    x,y=r["start_char"],r["end_char"]
    if type(x) is not int or type(y) is not int or not 0<=x<y<=len(ev["evidence"]["text"]) or ev["evidence"]["text"][x:y]!=r.get("text"):raise ValueError("nested_span_mismatch")
    return {"start_char":x,"end_char":y,"text":r["text"]}
def normalize_review(row,ctx):
    """Semantics are reviewer attestations, validated structurally and against native bytes."""
    required_text(row,"kind","reviewer","evidence_ref")
    k=row["kind"];src=ctx.verify(row["evidence"]);r={"schema_version":SCHEMA_VERSION,"kind":k,"evidence":src,
        "reviewer":row["reviewer"].strip(),"evidence_ref":row["evidence_ref"].strip(),"source_available_at":ctx.availability(src["document_id"]),
        "legal_effect":"NOT_ADJUDICATED","legal_effect_confidence":"UNASSESSED","eligible_for_legal_state_update":False}
    target=None
    if k=="DATE":
        role=row["date_kind"];precision=row["precision"];value=row.get("date_value")
        if role not in DATE_KINDS:raise ValueError("invalid_date_kind")
        lo,hi=date_range(precision,value)
        if precision!="UNKNOWN":
            # Exactly matching labelled span required for date semantics; no URL, title or filing-year inference.
            candidates=parse_dates(src["text"])
            if not any(x["date_kind"]==role and x["precision"]==precision and x["date_value"]==value for x in candidates):raise ValueError("date_label_or_value_not_supported_by_span")
            if lo>timestamp(r["source_available_at"]).date().isoformat():raise ValueError("date_after_observed_release")
        r.update(date_kind=role,precision=precision,date_value=value,date_min=lo,date_max=hi)
    elif k=="COURT_METADATA":
        required_text(row,"court","jurisdiction")
        # This is a reviewer-asserted court/bench identity, not an inferred hierarchy rank.
        size=row.get("bench_size")
        if size is not None and (type(size) is not int or not 1<=size<=100):raise ValueError("invalid_bench_size")
        r.update(court=row["court"].strip(),jurisdiction=row["jurisdiction"].strip(),bench_size=size)
    elif k in {"TREATMENT","HISTORY"}:
        target=ctx.verify(row["target_evidence"])
        if target["document_id"]==src["document_id"]:raise ValueError("self_relationship")
        r.update(target_evidence=target,target_available_at=ctx.availability(target["document_id"]))
        required_text(row,"identity_review_ref")
        r["identity_review_ref"]=row["identity_review_ref"].strip()
        if k=="HISTORY":
            if row["history_type"] not in HISTORY or row["relationship"] not in RELATIONSHIPS:raise ValueError("invalid_history_label")
            if row.get("actor") not in ACTORS or row.get("polarity") not in POLARITIES:raise ValueError("invalid_history_attribution")
            r.update(history_type=row["history_type"],relationship=row["relationship"],actor=row["actor"],polarity=row["polarity"],
                     observed_claim="REVIEWER_ATTESTED_OBSERVATION")
        else:
            if row["actor"] not in ACTORS or row["treatment"] not in TREATMENTS or row["polarity"] not in POLARITIES:raise ValueError("invalid_treatment_label")
            treatment_scope=row["treatment_scope"]
            if treatment_scope not in {"PROPOSITION","WHOLE_CASE_CLAIM","UNSPECIFIED"}:raise ValueError("invalid_treatment_scope")
            citation=nested(row,"citation_span");predicate=nested(row,"predicate_span") if row.get("predicate_span") else None
            if row["treatment"] not in {"UNKNOWN","REFERRED_TO"} and predicate is None:raise ValueError("nonneutral_requires_predicate_span")
            prop=ctx.verify(row["proposition_evidence"]) if row.get("proposition_evidence") else None
            para=row.get("referenced_paragraph")
            if para is not None and (not isinstance(para,str) or not re.fullmatch(r"[0-9]+(?:[A-Za-z]|[.][0-9]+)*",para)):raise ValueError("invalid_paragraph_label")
            if treatment_scope=="PROPOSITION" and prop is None:raise ValueError("proposition_scope_requires_exact_target_quote")
            if prop and (prop["document_version_id"]!=target["document_version_id"] or treatment_scope!="PROPOSITION"):raise ValueError("proposition_version_or_scope_mismatch")
            if para is not None and not prop:raise ValueError("paragraph_requires_proposition")
            if para is not None and not re.match(r"\s*(?:para(?:graph)?\s+|\()?" + re.escape(para) + r"(?:[.)]|\s)",prop["text"],re.I):
                raise ValueError("paragraph_label_not_in_target_quote")
            source_quote=nested(row,"source_quote_span") if row.get("source_quote_span") else None
            if source_quote and (prop is None or source_quote["text"] not in prop["text"]):raise ValueError("source_quote_not_in_target_proposition")
            r.update(actor=row["actor"],treatment=row["treatment"],polarity=row["polarity"],treatment_scope=treatment_scope,
                     citation_span=citation,predicate_span=predicate,proposition_evidence=prop,referenced_paragraph=para,source_quote_span=source_quote,
                     observed_claim="REVIEWER_ATTESTED_OBSERVATION",judicial_affirmed_claim=row["actor"]=="COURT" and row["polarity"]=="AFFIRMED" and row["treatment"] not in {"UNKNOWN","REFERRED_TO"})
    else:raise ValueError("unsupported_record_kind")
    # Identity independent of reviewer and label. Contradictions are retained as variants.
    # Date roles deliberately share an identity at a particular span, so disagreements are surfaced.
    # Citation span anchors a treatment within its page/context; target remains a claim, so conflicting targets share identity.
    key=[k,src["document_version_id"],src["page_index"]]
    if k=="TREATMENT":
        c=r["citation_span"];key.extend([src["start_char"]+c["start_char"],src["start_char"]+c["end_char"]])
    else:key.extend([src["start_char"],src["end_char"]])
    r["event_id"]="OBS_"+hash_value(key)
    r["release_id"]=ctx.rid;r["scope"]=ctx.scope
    return r
