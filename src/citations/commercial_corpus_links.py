"""Release-bound local identity evidence; legacy authority IDs remain unchanged."""
from __future__ import annotations
from collections import Counter,defaultdict
from itertools import combinations
from pathlib import Path
import re
import fitz
from src.citations.commercial_identity import normalize_name,normalize_reporters
from src.citations.commercial_span_detector import reporter_hits,detect,sha
from src.ingestion.commercial_release import current_release,verify_member,hash_value
from src.ingestion.commercial_page_ocr import read_pdf
from src.processing.commercial_evidence import version_id

COURTS={"supreme court":"Supreme Court of India","supreme court of india":"Supreme Court of India",
        "high court of delhi":"Delhi High Court","delhi high court":"Delhi High Court",
        "high court of madras":"Madras High Court","madras high court":"Madras High Court",
        "high court of bombay":"Bombay High Court","bombay high court":"Bombay High Court",
        "high court of calcutta":"Calcutta High Court","calcutta high court":"Calcutta High Court",
        "high court of gauhati":"Gauhati High Court","gauhati high court":"Gauhati High Court"}
def court_name(value):
    s=" ".join(str(value or "").split())
    return COURTS.get(s.casefold(),s or None)

def case_number(value):
    # Preserve the raw case-number prefix; no inference from filing year.
    match=re.match(r"^(.{1,70}?\d{4})\s+of\s+",str(value or "").strip(),re.I)
    return " ".join(match[1].split()).upper() if match else None

def title_name(value):
    s=str(value or "").strip()
    # Manifest often contains "CRA/259/2017 of ..."; do not treat year as decision date.
    s=re.sub(r"^.{1,70}?\d{4}\s+of\s+","",s,flags=re.I)
    return normalize_name(s)

def authority(row):
    cid=row.get("case_id")
    if not isinstance(cid,str) or not cid:raise ValueError("authority_id_required")
    unsupported=[];supported=[]
    for r in row.get("reporter_citations",[]):
        try:supported.extend(normalize_reporters([r]))
        except (ValueError,TypeError,AttributeError):unsupported.append(r)
    return {"case_id":cid,"name":normalize_name(row.get("canonical_name")),
            "reporters":sorted(set(supported)),"unsupported_reporters":unsupported,
            "needs_review":bool(row.get("needs_review")),"authority_sha256":hash_value(row)}

def required_text(row,*fields):
    if not all(isinstance(row.get(k),str) and row[k].strip() for k in fields):raise ValueError("review_evidence_required")

def catalog(root,scope,review_rows):
    """Open only approved snapshot members. Reviewer must identify SELF_REPORTER, not body citations.
    Exact page slice confirms bytes, not the reviewer's legal claim."""
    rid,release=current_release(root,scope);by_doc=defaultdict(list)
    seen=set();docs=[]
    for r in review_rows:
        required_text(r,"document_id","document_version_id","reviewer","evidence_ref","text","page_text_sha256","kind")
        if r["kind"]!="SELF_REPORTER":raise ValueError("unsupported_identity_evidence_kind")
        key=(r["document_id"],r["page_index"],r["start_char"],r["end_char"])
        if key in seen:raise ValueError("duplicate_identity_evidence")
        seen.add(key);by_doc[r["document_id"]].append(r)
    for member in release["members"]:
        record=member["record"];did=record["document_id"];h=record["expected_sha256"];ver=version_id(did,h)
        p=verify_member(root,member,scope,historical=True);data,_=read_pdf(p,h)
        evidence=[];candidates=[]
        with fitz.open(stream=data,filetype="pdf") as pdf:
            # Header candidates are suggestions ONLY. No body citation is an identity assertion.
            if pdf.page_count:
                native=pdf[0].get_text("text")
                for a,b,kind,reporter in reporter_hits(native[:1800]):
                    candidates.append({"document_id":did,"document_version_id":ver,"page_index":0,
                       "page_text_sha256":sha(native),"start_char":a,"end_char":b,"text":native[a:b],
                       "reporter":reporter,"status":"UNREVIEWED_HEADER_CANDIDATE"})
            for r in by_doc.pop(did,[]):
                i,a,b=r["page_index"],r["start_char"],r["end_char"]
                if r["document_version_id"]!=ver:raise ValueError("stale_identity_review")
                if any(type(x) is not int for x in (i,a,b)) or not 0<=i<pdf.page_count:raise ValueError("bad_identity_location")
                native=pdf[i].get_text("text")
                if not 0<=a<b<=len(native) or native[a:b]!=r["text"] or sha(native)!=r["page_text_sha256"]:raise ValueError("identity_evidence_mismatch")
                rep=normalize_reporters([r["text"]])[0]
                evidence.append({**r,"reporter":rep,"pdf_sha256":h,"status":"REVIEWER_ATTESTED"})
        docs.append({"document_id":did,"document_version_id":ver,"pdf_sha256":h,"source":record["source"],
                    "source_url":record.get("url"),"title_raw":record.get("title"),"normalized_title":title_name(record.get("title")),
                    "court_raw":record.get("court"),"court_normalized":court_name(record.get("court")),
                    "case_number_candidate":case_number(record.get("title")),
                    "metadata_year_raw":record.get("year"),"decision_year":None,
                    "reporters":sorted({r["reporter"] for r in evidence}),"identity_evidence":evidence,"header_candidates":candidates})
    if by_doc:raise ValueError("review_document_outside_release")
    if current_release(root,scope)[0]!=rid:raise ValueError("active_release_changed")
    return rid,docs

def resolve(rows,docs,reviews=()):
    """Exact reviewed self-reporters first. Titles alone are candidates. Explicit
    human links must refer to the exact legacy record and document version."""
    auth=[authority(r) for r in rows];by_id={d["document_id"]:d for d in docs}
    if len(by_id)!=len(docs) or len({a["case_id"] for a in auth})!=len(auth):raise ValueError("duplicate_identity")
    index=defaultdict(set);names=defaultdict(set)
    for d in docs:
        for r in d["reporters"]:index[r].add(d["document_id"])
        if d["normalized_title"]:names[d["normalized_title"]].add(d["document_id"])
    manual={}
    for r in reviews:
        required_text(r,"case_id","authority_sha256","document_id","document_version_id","reviewer","evidence_ref")
        if r["case_id"] in manual:raise ValueError("duplicate_manual_link")
        manual[r["case_id"]]=r
    out=[]
    for a in auth:
        cid=a["case_id"];sets=[index[r] for r in a["reporters"]]
        known=set().union(*sets) if sets else set()
        title_matches=names.get(a["name"],set());candidates=known|title_matches
        target=None;reason="no_local_candidate";status="UNRESOLVED";evidence=[]
        if a["needs_review"] or a["unsupported_reporters"]:
            status="REVIEW";reason="legacy_authority_requires_review"
        elif len(known)>1:
            status="REVIEW";reason="reporter_conflict"
        elif len(known)==1:
            did=next(iter(known));d=by_id[did]
            if a["name"] and d["normalized_title"] and a["name"]!=d["normalized_title"]:
                status="REVIEW";reason="reporter_name_disagreement"
            elif not all(sets):
                status="REVIEW";reason="unverified_reporter_alternative"
            else:
                target=did;status="EXACT_REVIEWED_IDENTIFIER";reason="all_reporters_match_one_reviewed_document"
                evidence=[r for r in d["identity_evidence"] if r["reporter"] in a["reporters"]]
        elif title_matches:
            status="REVIEW";reason="ambiguous_title" if len(title_matches)>1 else "title_only"
        r=manual.pop(cid,None)
        if r:
            d=by_id.get(r["document_id"])
            if r["authority_sha256"]!=a["authority_sha256"] or not d or r["document_version_id"]!=d["document_version_id"]:
                raise ValueError("stale_manual_link")
            # Contradictory reporter identifiers cannot be silently overridden.
            if len(known)>1 or known and d["document_id"] not in known:
                target=None;status="REVIEW";reason="manual_link_reporter_conflict"
            else:
                target=d["document_id"];status="REVIEWER_ATTESTED_LINK";reason="explicit_local_identity_review";evidence=[r]
        out.append({**a,"candidate_document_ids":sorted(candidates),"target_document_id":target,
                    "target_document_version_id":by_id[target]["document_version_id"] if target else None,
                    "status":status,"reason":reason,"evidence":evidence})
    if manual:raise ValueError("manual_link_unknown_authority")
    return out

def alias_graph(rows,docs):
    """Evidence edges only. No transitive union, fuzzy match, or reporter adjacency merge."""
    nodes=set();edges=[];claims=defaultdict(set)
    for d in docs:
        for r in d["reporters"]:claims[r].add(d["document_id"]);nodes.add(r)
    for d in docs:
        ev=defaultdict(list)
        for r in d["identity_evidence"]:ev[r["reporter"]].append(r)
        for a,b in combinations(d["reporters"],2):
            conflict=len(claims[a]|claims[b])>1
            edges.append({"left":a,"right":b,"document_id":d["document_id"],"document_version_id":d["document_version_id"],
                          "status":"REVIEW_CONFLICT" if conflict else "REVIEWER_ATTESTED_EQUIVALENCE",
                          "evidence":ev[a]+ev[b]})
    for row in rows:
        r=authority(row);nodes.update(r["reporters"])
        for a,b in combinations(r["reporters"],2):
            edges.append({"left":a,"right":b,"case_id":r["case_id"],"status":"LEGACY_CO_OCCURRENCE_UNVERIFIED",
                "authority_sha256":r["authority_sha256"],"conflicting_local_claim":len(claims[a]|claims[b])>1})
    return {"nodes":sorted(nodes),"edges":edges,"conflicting_reporters":{r:sorted(v) for r,v in sorted(claims.items()) if len(v)>1},
            "transitive_equivalence_inferred":False}

def summary(links):
    n=len(links);verified=sum(x["target_document_id"] is not None for x in links)
    return {"authorities":n,"local_links":verified,"local_match_rate":verified/n if n else None,
            "statuses":dict(Counter(x["status"] for x in links)),"reasons":dict(Counter(x["reason"] for x in links))}
