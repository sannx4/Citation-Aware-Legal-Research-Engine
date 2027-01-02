"""Day 050: conservative, exact-offset JSONL linker. Existing statute_linker.py remains untouched."""
from __future__ import annotations
from collections import defaultdict,Counter
import re,csv,json
from src.ingestion.commercial_release import hash_value
from src.processing.commercial_evidence import digest
from src.statutes.commercial_statute_audit import sid,TOP

ALIASES={
 "CONST_INDIA_1950":("Constitution of India","Indian Constitution","Constitution"),
 "IPC_1860":("Indian Penal Code, 1860","Indian Penal Code","IPC","I.P.C."),
 "EVIDENCE_ACT_1872":("Indian Evidence Act, 1872","Indian Evidence Act","Evidence Act","IEA","I.E.A."),
 "CRPC_1973":("Code of Criminal Procedure, 1973","Code of Criminal Procedure","Criminal Procedure Code","CrPC","Cr.P.C."),
 "IT_ACT_2000":("Information Technology Act, 2000","Information Technology Act","IT Act","I.T. Act"),
 "BNS_2023":("Bharatiya Nyaya Sanhita, 2023","Bharatiya Nyaya Sanhita","BNS","B.N.S."),
 "BNSS_2023":("Bharatiya Nagarik Suraksha Sanhita, 2023","Bharatiya Nagarik Suraksha Sanhita","BNSS","B.N.S.S."),
 "BSA_2023":("Bharatiya Sakshya Adhiniyam, 2023","Bharatiya Sakshya Adhiniyam","BSA","B.S.A.")}
def alias_rx(a):
    return re.escape(a).replace(r"\ ",r"[ \t]+").replace(r"\.",r"\.")
RX=[(s,re.compile(r"(?<!\w)"+alias_rx(a)+r"(?!\w)",re.I)) for s,aa in ALIASES.items() for a in aa]
NUM=r"\d{1,4}[A-Za-z]{0,3}(?:[ \t]*\([0-9A-Za-z]+\))*"
REF=re.compile(r"(?<!\w)(?P<type>Sections?|Secs?\.?|S\.|Articles?|Arts?\.?)[ \t]+(?P<nums>"+NUM+r"(?:[ \t]*(?:,|and\b|or\b|&|/|to\b|[-–—])[ \t]*"+NUM+r")*)(?!\w)",re.I)
TOKEN=re.compile(NUM)
SUFFIX=re.compile(r"[ \t]*(?:of[ \t]+(?:the[ \t]+)?|under[ \t]+(?:the[ \t]+)?)?",re.I)
PREFIX=re.compile(r"[ \t]*(?::[ \t]*)?",re.I)
def aliases(text):
    hit=[]
    for s,rx in RX:
        for m in rx.finditer(text):hit.append((m.start(),m.end(),s,m.group()))
    out=[]
    for h in sorted(hit,key=lambda x:(x[0],-(x[1]-x[0]),x[2])):
        if not out or h[0]>=out[-1][1]:out.append(h)
    return out
def clause(text,span,hits):
    # Mask only known abbreviation periods and reference keyword dots, not sentence boundaries.
    masked=list(text)
    for a,b,_,_ in hits:
        for i in range(a,b):
            if masked[i]=="." and i<b-1:masked[i]="~"
            elif masked[i]=="." and i==b-1 and re.match(r"[ \t]*(?:,|or\b|and\b|&)",text[b:],re.I):masked[i]="~"
    for m in re.finditer(r"(?i)\b(?:sec|secs|art|arts|s)\.(?=[ \t]+\d)",text):masked[m.end()-1]="~"
    marks=[m for m in re.finditer(r"[.!?;\n]", "".join(masked))]
    # Trailing period inside the explicitly attached alias is allowed as terminal.
    a=max((m.end() for m in marks if m.end()<=span[0]),default=0)
    b=min((m.start() for m in marks if m.start()>=span[1]),default=len(text))
    return a,b
def link_text(text,document_id,chunk_id,provisions,edition_states=None):
    if not isinstance(text,str):raise ValueError("chunk_text_required")
    h=digest(text);hits=aliases(text);out=[]
    for m in REF.finditer(text):
        a,b=clause(text,m.span(),hits)
        adjacent=[]
        for x,y,s,_ in hits:
            if x>=m.end() and x<=b and SUFFIX.fullmatch(text[m.end():x]):adjacent.append((x,y,s,"SUFFIX"))
            if y<=m.start() and x>=a and PREFIX.fullmatch(text[y:m.start()]):adjacent.append((x,y,s,"PREFIX"))
        competing={s for x,y,s,_ in hits if a<=x<=b}
        unique={x[2] for x in adjacent};target=next(iter(unique)) if len(unique)==1 and len(competing)<=1 else None
        num_text=m["nums"]
        isrange=bool(re.search(r"(?:\bto\b|[-–—])",num_text,re.I))
        typ="ARTICLE" if m["type"].lower().startswith("art") else "SECTION"
        if isrange:
            tokens=[(num_text,m.start("nums"),m.end("nums"))]
        else:tokens=[(t.group(),m.start("nums")+t.start(),m.start("nums")+t.end()) for t in TOKEN.finditer(num_text)]
        for raw,x,y in tokens:
            child=None;number=None
            if not isrange:
                match=re.fullmatch(r"(\d+[A-Za-z]{0,3})(.*)",raw)
                number=match[1].upper();child=re.sub(r"\s+","",match[2]) or None
            candidates=provisions.get((target,typ,number),[]) if target and number else []
            if isrange:status="UNRESOLVED_RANGE"
            elif len(unique)>1 or len(competing)>1:status="UNRESOLVED_AMBIGUOUS_ACT"
            elif not target:status="UNRESOLVED_NO_EXPLICIT_ACT"
            elif (target=="CONST_INDIA_1950")!=(typ=="ARTICLE"):status="UNRESOLVED_TYPE_MISMATCH"
            elif len(candidates)!=1:status="UNRESOLVED_PROVISION_MISSING" if not candidates else "UNRESOLVED_DUPLICATE_PROVISION"
            elif candidates[0].get("needs_review"):status="CANDIDATE_PROVISION_REVIEW_REQUIRED"
            elif child:status="PARTIAL_PARENT_ONLY"
            else:status="EXPLICIT_LOCAL_PROVISION_MATCH"
            chosen=candidates[0] if len(candidates)==1 and status in {"CANDIDATE_PROVISION_REVIEW_REQUIRED","PARTIAL_PARENT_ONLY","EXPLICIT_LOCAL_PROVISION_MATCH"} else None
            act_span=next((z for z in adjacent if z[2]==target),None)
            record={"schema_version":1,"document_id":document_id,"chunk_id":chunk_id,"chunk_text_sha256":h,
                "start_char":x,"end_char":y,"text":text[x:y],"reference_start":m.start(),"reference_end":m.end(),"reference_text":m.group(),
                "statute_id":target,"provision_type":typ,"number":number,"subreference":child,
                "explicit_act_span":{"start_char":act_span[0],"end_char":act_span[1],"text":text[act_span[0]:act_span[1]]} if act_span else None,
                "candidate_provision_id":chosen["provision_id"] if chosen else None,
                "candidate_sha256":hash_value(chosen) if chosen else None,"candidate_ids":[c["provision_id"] for c in candidates],
                "edition_state":(edition_states or {}).get(target,"BLOCKED_UNVERIFIED_EDITION"),
                "status":status,"needs_review":True,"legal_applicability":"NOT_DETERMINED","publication_allowed":False}
            record["mention_id"]=hash_value(record);out.append(record)
    return out
def provision_index(rows):
    result=defaultdict(list)
    for r in rows:
        if r["provision_type"] in TOP:result[sid(r["statute_id"]),r["provision_type"],str(r["number"]).upper()].append(r)
    return result
def link_chunks(chunks,provisions,edition_states=None):
    idx=provision_index(provisions);out=[];seen=set()
    for c in chunks:
        did=c["document_id"];cid=c["chunk_id"]
        if (did,cid) in seen:raise ValueError("duplicate_chunk_id")
        seen.add((did,cid))
        text=c.get("text",c.get("chunk_text"))
        out+=link_text(text,did,cid,idx,edition_states)
    return out
def csv_adapter(path,rows):
    fields=["document_id","chunk_id","mention_id","citation_text","statute_id","provision_type","number","subreference","provision_id","resolution_status","needs_review","publication_allowed"]
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:w.writerow({**{k:r.get(k) for k in fields},"citation_text":r["reference_text"],"provision_id":r["candidate_provision_id"],"resolution_status":r["status"]})
