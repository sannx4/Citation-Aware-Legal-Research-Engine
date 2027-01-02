"""Days 056–059: review-gated crosswalks, transition and comparison contracts."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from difflib import unified_diff
import math
import re

from src.ingestion.commercial_release import hash_value
from src.citations.commercial_temporal_evidence import ReleaseEvidence, parse_dates, timestamp
from src.statutes.commercial_statute_audit import TOP, sid
from src.statutes.commercial_statute_history import (key, statute, day, review, text_field, normalized)
from src.statutes.commercial_provision_resolution import Hierarchy

PAIRS = (("IPC_1860","BNS_2023"),("CRPC_1973","BNSS_2023"),("EVIDENCE_ACT_1872","BSA_2023"))
RELATIONS = {"EXACT", "PARTIAL", "SPLIT", "MERGED", "NON_EQUIVALENT", "UNCERTAIN"}
STOP = set("the a an of in to and or as is be by for with on under this that such any shall may from it at which where who not".split())

def tokens(row):
    # Bounded lexical retrieval, not a semantic or legal equivalence model.
    t = (row.get("title") or "") + " " + (row.get("text") or "")[:16000]
    return {x for x in re.findall(r"[^\W\d_]{3,}", t.casefold()) if x not in STOP}

def candidate_key(r):
    return key(f"{sid(r['statute_id'])}:{r['provision_type']}:{r['number']}")

def crosswalk_candidates(hierarchy: Hierarchy, pair, top_k=5):
    if pair not in PAIRS or type(top_k) is not int or not 1<=top_k<=20:
        raise ValueError("invalid_crosswalk_parameters")
    old,new=pair
    groups=defaultdict(list)
    for row in hierarchy.audit["eligible"]:
        if row["provision_type"] not in TOP or sid(row["statute_id"]) not in pair or not hierarchy.identity(row):
            continue
        try:
            k=candidate_key(row)
        except ValueError:
            continue
        if row.get("provision_status") in {"REPEALED","OMITTED"}:
            continue
        groups[sid(row["statute_id"])].append((k,row,tokens(row)))
    inverted=defaultdict(list)
    for i,(_,_,terms) in enumerate(groups[new]):
        for word in terms:
            inverted[word].append(i)
    n=len(groups[new])
    # Downweight generic terms across the target act.
    weights={w:math.log((1+n)/(1+len(ids)))+1 for w,ids in inverted.items()}
    for old_key,row,terms in groups[old]:
        scores=defaultdict(float)
        for word in sorted(terms):
            for i in inverted.get(word,()):
                scores[i]+=weights[word]
        options=[]
        for i,overlap in scores.items():
            target_key,target,tt=groups[new][i]
            total=sum(weights.get(w,math.log(1+n)+1) for w in sorted(terms|tt))
            score=overlap/total if total else 0
            options.append((score,target_key,target))
        options.sort(key=lambda x:(-x[0],x[1]))
        out=[]
        for score,target_key,target in options[:top_k]:
            src=hierarchy.identity(row);dst=hierarchy.identity(target)
            out.append({"old_key":old_key,"new_key":target_key,"old_candidate":src,"new_candidate":dst,
                        "old_title":row.get("title"),"new_title":target.get("title"),
                        "lexical_similarity":round(score,6),"relation":"UNASSESSED",
                        "review_state":"CANDIDATE_ONLY","evidence_origin":"PARSER_ROW_TEXT",
                        "automatic_replacement":False,"publication_allowed":False})
        yield {"old_key":old_key,"old_candidate":hierarchy.identity(row),"candidates":out,
               "status":"REVIEW_REQUIRED" if out else "NO_LEXICAL_CANDIDATES",
               "automatic_replacement":False}

def checked_versions(store, ids, conn):
    if not isinstance(ids,list) or not ids or len(ids)>20 or len(set(ids))!=len(ids):
        raise ValueError("unique_version_ids_required")
    return [store.version_checked(x,conn) for x in sorted(ids)]

def crosswalk(store,req,conn):
    r=review(req);pair=(statute(req["old_statute_id"]),statute(req["new_statute_id"]))
    if pair not in PAIRS:
        raise ValueError("unsupported_crosswalk_pair")
    left=checked_versions(store,req["old_version_ids"],conn)
    right=checked_versions(store,req["new_version_ids"],conn)
    if any(v["statute_id"]!=pair[0] for v in left) or any(v["statute_id"]!=pair[1] for v in right):
        raise ValueError("crosswalk_statute_mismatch")
    relation=req["relation"]
    if relation not in RELATIONS:
        raise ValueError("invalid_crosswalk_relation")
    counts=(len(left),len(right))
    if ((relation=="EXACT" and counts!=(1,1)) or
            (relation=="SPLIT" and not (counts[0]==1 and counts[1]>=2)) or
            (relation=="MERGED" and not (counts[0]>=2 and counts[1]==1))):
        raise ValueError("crosswalk_cardinality_mismatch")
    # Reject multiple editions of the same identity on one side; they are not a split.
    for rows in (left,right):
        if len({v["provision_key"] for v in rows})!=len(rows):
            raise ValueError("duplicate_crosswalk_provision_identity")
    if any(v["available_on"]>r["reviewed_on"] for v in left+right):
        raise ValueError("mapping_review_predates_version")
    # The exact reviewed version body spans are retained by reference; additional
    # explicit evidence may identify the differences or drafting history.
    a=store.spans(req["old_evidence"],conn,required_statute=pair[0],edition_only=True)
    b=store.spans(req["new_evidence"],conn,required_statute=pair[1],edition_only=True)
    # Evidence must be anchored inside each specific reviewed version body.
    for rows,spans in ((left,a),(right,b)):
        for ev in spans:
            if not any(_inside(ev,x) for v in rows for x in v["body_spans"]):
                raise ValueError("mapping_span_not_in_version")
        if any(not any(_inside(ev,x) for ev in spans for x in v["body_spans"]) for v in rows):
            raise ValueError("mapping_missing_version_evidence")
    rationale=text_field(req,"equivalence_rationale") if relation=="EXACT" else None
    # An EXACT label is a reviewer assertion, never derived from textual similarity.
    # Different wording remains visible even when a reviewer records equivalence.
    identical=counts==(1,1) and normalized(left[0]["body"])==normalized(right[0]["body"])
    return store._put("CROSSWALK",{**r,"old_statute_id":pair[0],"new_statute_id":pair[1],
        "old_version_ids":[x["record_id"] for x in left],"new_version_ids":[x["record_id"] for x in right],
        "old_keys":[x["provision_key"] for x in left],"new_keys":[x["provision_key"] for x in right],
        "relation":relation,"equivalence_rationale":rationale,"wording_identical":identical,"difference_summary":text_field(req,"difference_summary"),
        "scope_notes":text_field(req,"scope_notes"),"old_evidence":a,"new_evidence":b,
        "confidence":"UNCERTAIN" if relation=="UNCERTAIN" else "REVIEWER_ATTESTED_NOT_ADJUDICATED",
        "available_on":store.available(r,a+b,conn),"automatic_replacement":False},conn)

def _inside(inner,outer):
    return (inner["source_id"]==outer["source_id"] and inner["page_index"]==outer["page_index"]
            and outer["start_char"]<=inner["start_char"]<inner["end_char"]<=outer["end_char"])

def checked_crosswalk(store,rid,conn):
    m=store.get(rid,"CROSSWALK",conn=conn)
    checked_versions(store,m["old_version_ids"],conn)
    checked_versions(store,m["new_version_ids"],conn)
    for span in m["old_evidence"]+m["new_evidence"]:
        store.verify_span(span,conn,edition_only=True)
    return m

def gold(store,req,conn):
    r=review(req)
    m=checked_crosswalk(store,req["mapping_id"],conn)
    if r["reviewer"].casefold()==m["reviewer"].casefold() or r["reviewed_on"]<m["available_on"]:
        raise ValueError("independent_gold_review_required")
    verdict=req["verdict"]
    if verdict not in {"CONFIRMED","DISPUTED","INSUFFICIENT"}:
        raise ValueError("invalid_gold_verdict")
    if m["relation"]=="UNCERTAIN" and verdict=="CONFIRMED":
        raise ValueError("uncertain_mapping_not_gold")
    return store._put("GOLD",{**r,"mapping_id":m["record_id"],"verdict":verdict,
                             "independent_reference":text_field(req,"independent_reference"),
                             "review_notes":text_field(req,"review_notes"),
                             "available_on":r["reviewed_on"]},conn)

def interpretation(store,req,conn):
    r=review(req)
    v=store.version_checked(req["version_id"],conn)
    if store.synthetic:
        raise ValueError("synthetic_judgment_import_not_supported")
    if v["available_on"]>r["reviewed_on"]:
        raise ValueError("interpretation_review_predates_version")
    scope=req["scope"]
    rid=req["release_id"]
    if scope not in {"research","commercial"} or not rid:
        raise ValueError("approved_release_required")
    ctx=ReleaseEvidence(store.root,scope,rid)
    ev=ctx.verify(req["interpretation_evidence"])
    date_ev=ctx.verify(req["decision_date_evidence"])
    if ev["document_version_id"]!=date_ev["document_version_id"]:
        raise ValueError("judgment_date_document_mismatch")
    d=day(req["decision_date"])
    if not any(x["date_kind"]=="DECISION" and x["precision"]=="EXACT" and x["date_value"]==d for x in parse_dates(date_ev["text"])):
        raise ValueError("decision_date_evidence_required")
    known=timestamp(ctx.availability(ev["document_id"])).date().isoformat()
    if max(known,d)>r["reviewed_on"]:
        raise ValueError("interpretation_review_predates_judgment")
    ctx.check()
    return store._put("INTERPRETATION",{**r,"version_id":v["record_id"],"scope":scope,"release_id":rid,
        "interpretation_evidence":ev,"decision_date_evidence":date_ev,"decision_date":d,
        "proposition_scope":text_field(req,"proposition_scope"),
        "observed_interpretation":text_field(req,"observed_interpretation"),
        "actor":req["actor"] if req["actor"] in {"COURT","PARTY","QUOTED_AUTHORITY","UNKNOWN"} else _bad_actor(),
        "available_on":r["reviewed_on"],"judicial_effect":"NOT_ADJUDICATED"},conn)

def _bad_actor():
    raise ValueError("invalid_interpretation_actor")

def import_record(store,kind,req,conn):
    return {"CROSSWALK":crosswalk,"GOLD":gold,"INTERPRETATION":interpretation}[kind](store,req,conn)

def mapping_report(store, groups):
    """Gold recall over reviewed positive mappings only. No unlabelled cases as negatives."""
    candidates={(x["old_key"],x["new_key"]) for g in groups for x in g["candidates"]}
    edition_pairs={(x["old_key"],x["new_key"],x["old_candidate"]["pdf_sha256"],x["new_candidate"]["pdf_sha256"])
                   for g in groups for x in g["candidates"]}
    with closing(store.connect()) as c:
        mappings=store.list("CROSSWALK",conn=c)
        golds=store.list("GOLD",conn=c)
        verdicts=defaultdict(set)
        for g in golds:
            verdicts[g["mapping_id"]].add(g["verdict"])
        expected=set();expected_versions=set();conflicts=0
        details=[]
        for m in mappings:
            checked_crosswalk(store,m["record_id"],c)
            votes=verdicts[m["record_id"]]
            if len(votes)>1:conflicts+=1
            if votes!={"CONFIRMED"} or m["relation"] in {"NON_EQUIVALENT","UNCERTAIN"}:
                continue
            pairs={(a,b) for a in m["old_keys"] for b in m["new_keys"]}
            expected|=pairs
            old=[store.get(v,"VERSION",conn=c) for v in m["old_version_ids"]]
            new=[store.get(v,"VERSION",conn=c) for v in m["new_version_ids"]]
            ep={(a["provision_key"],b["provision_key"],
                 store.get(a["edition_source_id"],"SOURCE",conn=c)["pdf_sha256"],
                 store.get(b["edition_source_id"],"SOURCE",conn=c)["pdf_sha256"]) for a in old for b in new}
            expected_versions|=ep
            details.append({"mapping_id":m["record_id"],"expected_pairs":len(pairs),
                            "retrieved_key_pairs":len(pairs&candidates),"retrieved_edition_pairs":len(ep&edition_pairs)})
        return {"reviewed_mappings":len(mappings),"reviewed_by_pair":dict(Counter(
            m["old_statute_id"]+"->"+m["new_statute_id"] for m in mappings)),
            "gold_reviews":len(golds),"conflicting_gold_mappings":conflicts,
            "gold_positive_pairs":len(expected_versions),"retrieved_gold_pairs":len(expected_versions&edition_pairs),
            "key_only_candidate_hits":len(expected&candidates),"key_only_expected_pairs":len(expected),
            "reviewed_positive_pair_recall":len(expected_versions&edition_pairs)/len(expected_versions) if expected_versions else None,
            "precision":None,"gold_details":details,"automatic_replacement":False,
            "status":"REVIEWED_GOLD_SAMPLE_ONLY" if expected else "BLOCKED_NO_CONFIRMED_GOLD_MAPPINGS"}

def transition_query(store, old, new, facts, knowledge_as_of):
    old,new=statute(old),statute(new)
    if not isinstance(facts,dict):
        raise ValueError("fact_dates_object_required")
    clean={k:day(v) for k,v in facts.items() if v is not None}
    knowledge=day(knowledge_as_of)
    result=[]
    with closing(store.connect()) as c:
        for row in store.list("TRANSITION",conn=c):
            if (row["old_statute_id"],row["new_statute_id"])!=(old,new) or row["available_on"]>knowledge:
                continue
            repeal=store.event_checked(row["repeal_event_id"],c)
            commencement=store.event_checked(row["commencement_event_id"],c)
            for ev in row["savings_spans"]:
                store.verify_span(ev,c,required_statute=new)
            missing=[f for f in row["required_fact_dates"] if f not in clean]
            result.append({"transition":row,"repeal":repeal,"commencement":commencement,
                           "missing_fact_dates":missing,
                           "state":"MISSING_FACT_DATES" if missing else "FACT_DATES_PRESENT_REVIEW_REQUIRED",
                           "applicable_statute_id":None})
    return {"old_statute_id":old,"new_statute_id":new,"fact_dates":clean,"knowledge_as_of":knowledge,
            "records":result,"status":"REVIEW_REQUIRED" if result else "BLOCKED_NO_REVIEWED_TRANSITION",
            "legal_applicability":"NOT_DETERMINED","automatic_substitution":False,"publication_allowed":False}

def interpretations(store, version, cutoff, knowledge, scope):
    out=[];excluded=[]
    for row in store.list("INTERPRETATION"):
        if row["version_id"]!=version["record_id"] or row["scope"]!=scope:
            continue
        if row["decision_date"]>cutoff or row["available_on"]>knowledge:
            continue
        try:
            ctx=ReleaseEvidence(store.root,scope,row["release_id"])
            ctx.verify(row["interpretation_evidence"])
            ctx.verify(row["decision_date_evidence"])
            ctx.check()
        except (ValueError,KeyError,TypeError,OSError,RuntimeError):
            excluded.append({"record_id":row["record_id"],"reason":"release_or_evidence_not_currently_eligible"})
            continue
        out.append(row)
    return {"observations":out,"excluded":excluded}

def compare(store,left_key,right_key,left_date,right_date,knowledge_as_of,scope="research"):
    if scope not in {"research","commercial"}:
        raise ValueError("invalid_scope")
    left=store.as_of(left_key,left_date,knowledge_as_of)
    right=store.as_of(right_key,right_date,knowledge_as_of)
    a,b=left["version"],right["version"]
    differences=None;maps=[]
    if a and b:
        differences={"kind":"TEXTUAL_DIFF_NOT_LEGAL_ANALYSIS","identical_text":a["body"]==b["body"],
                     "unified_diff":list(unified_diff(a["body"].splitlines(),b["body"].splitlines(),
                                                    fromfile=a["record_id"],tofile=b["record_id"],lineterm=""))}
        with closing(store.connect()) as c:
            for m in store.list("CROSSWALK",conn=c):
                if m["available_on"]>knowledge_as_of:
                    continue
                x,y=a["record_id"],b["record_id"]
                if ((x in m["old_version_ids"] and y in m["new_version_ids"]) or
                    (y in m["old_version_ids"] and x in m["new_version_ids"])):
                    maps.append(checked_crosswalk(store,m["record_id"],c))
    return {"schema_version":1,"contract":"statute_comparison_v1",
            "status":"REVIEWED_TEXT_COMPARISON_ONLY" if a and b else "UNKNOWN_VERSION_REVIEW_REQUIRED",
            "left":left,"right":right,"textual_differences":differences,"reviewed_mapping_observations":maps,
            "mapping_relation_conflict":len({m["relation"] for m in maps})>1,
            "interpretation_links":{"left":interpretations(store,a,left_date,knowledge_as_of,scope) if a else None,
                                    "right":interpretations(store,b,right_date,knowledge_as_of,scope) if b else None},
            "legal_applicability":"NOT_DETERMINED","automatic_replacement":False,"publication_allowed":False}
