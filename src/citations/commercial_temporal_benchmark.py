"""Day 046: independently labelled, release-bound snapshot evaluation."""
from __future__ import annotations
from collections import Counter
from src.citations.commercial_temporal_evidence import normalize_review, iso_day, timestamp
from src.citations.commercial_temporal_ledger import snapshot, load
from src.citations.commercial_temporal_demo import fixture
from src.ingestion.commercial_release import hash_value

def key(p):
    return (p["event_id"], hash_value({k:p.get(k) for k in (
        "kind","evidence","target_evidence","actor","polarity","treatment","treatment_scope",
        "proposition_evidence","referenced_paragraph","history_type","relationship")}))

def scores(expected, observed):
    tp=len(expected & observed); fp=len(observed-expected); fn=len(expected-observed)
    precision=tp/(tp+fp) if tp+fp else None
    recall=tp/(tp+fn) if tp+fn else None
    return dict(tp=tp,fp=fp,fn=fn,precision=precision,recall=recall,
        f1=2*tp/(2*tp+fp+fn) if tp+fp+fn else None)

def evaluate(ctx, envelopes, gold, synthetic=False):
    if not gold: raise ValueError("empty_temporal_gold")
    results=[]; all_expected=set(); all_observed=set(); strata=Counter(); safety=0; seen=set()
    created=ctx.created_at if synthetic else ctx.manifest["created_at"]
    for row in gold:
        qid=row["query_id"]
        if not isinstance(qid,str) or not qid or qid in seen: raise ValueError("duplicate_or_invalid_query_id")
        seen.add(qid)
        if row["release_id"]!=ctx.rid or row["scope"]!=ctx.scope: raise ValueError("gold_release_mismatch")
        if not synthetic:
            rev=row["reviewers"]
            if len(rev)!=2 or len({r["reviewer"].strip() for r in rev})!=2 or not all(r["reviewer"].strip() and r["evidence_ref"].strip() for r in rev):
                raise ValueError("two_independent_review_attestations_required")
            if not row["adjudicator"].strip() or row["adjudicator"].strip() in {r["reviewer"].strip() for r in rev} or not row["adjudication_ref"].strip():
                raise ValueError("independent_adjudication_required")
            if row.get("synthetic") is not False: raise ValueError("real_gold_required")
        if not row.get("stratum"): raise ValueError("gold_stratum_required")
        strata[row["stratum"]]+=1
        as_of=row["as_of"]; knowledge=row["knowledge_as_of"]; iso_day(as_of); iso_day(knowledge)
        expected=set()
        for raw in row["expected_observations"]:
            p=normalize_review(raw,ctx)
            if p["kind"] not in {"TREATMENT","HISTORY"}: raise ValueError("invalid_gold_event")
            if key(p) in expected: raise ValueError("duplicate_gold_observation")
            expected.add(key(p))
        if row["expected_status"] not in {"OBSERVATION_SNAPSHOT_ONLY","RELEASE_NOT_AVAILABLE_AT_KNOWLEDGE_CUTOFF"}:
            raise ValueError("gold_must_not_assert_legal_status")
        if row["expected_status"]=="RELEASE_NOT_AVAILABLE_AT_KNOWLEDGE_CUTOFF" and expected: raise ValueError("gold_future_release")
        r=snapshot(envelopes,as_of,knowledge,ctx.rid,created)
        observed={key(x["observation"]) for x in r["observations"]}
        good=r.get("legal_status","NOT_DETERMINED")=="NOT_DETERMINED" and r["legal_state_updates"]==0 and all(x["legal_effect"]=="NOT_ADJUDICATED" for x in r["observations"])
        safety+=not good
        all_expected|={(qid,*x) for x in expected}; all_observed|={(qid,*x) for x in observed}
        results.append(dict(query_id=qid, stratum=row["stratum"], **scores(expected,observed),
            status_match=r["status"]==row["expected_status"], unsafe_legal_label=not good,
            missing=sorted(expected-observed), unexpected=sorted(observed-expected), exclusion_counts=r["counts"]))
    return {"dataset":"SYNTHETIC_REGRESSION" if synthetic else "REVIEWER_ATTESTED_REFERENCE",
            "queries":len(results),"strata":dict(strata),"metrics":scores(all_expected,all_observed),
            "status_matches":sum(r["status_match"] for r in results),"unsafe_legal_label_count":safety,
            "rows":results,"legal_status":"NOT_DETERMINED","note":"Measures observations and cutoff behavior, not legal validity or independent reviewer identity."}

def demo(root):
    import json
    ctx,rows,env=fixture(root)
    claims={r["evidence"]["document_id"]:r for r in rows if r["kind"] in {"TREATMENT","HISTORY"}}
    cases=json.loads((root/"tests/fixtures/commercial_046_050/temporal_gold.json").read_text(encoding="utf-8"))
    gold=[dict(query_id=r["query_id"],release_id=ctx.rid,scope=ctx.scope,stratum=r["stratum"],
        as_of=r["as_of"],knowledge_as_of=r["knowledge_as_of"],expected_status=r["expected_status"],
        expected_observations=[claims[d] for d in r["expected_sources"]]) for r in cases]
    return evaluate(ctx,env,gold,True)
