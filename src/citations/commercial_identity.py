"""Internal alias clusters, explicitly distinct from independently reviewed legal IDs."""
from __future__ import annotations
import re,unicodedata,itertools
from collections import defaultdict
from src.citations.commercial_span_detector import reporter_hits,sha

def normalize_name(value):
    if not value:return None
    s=unicodedata.normalize("NFKC",value).casefold()
    s=re.sub(r"\b(?:vs?\.?|versus)\s+","v ",s)
    s=re.sub(r"[.,'’]","",s);s=re.sub(r"\s+"," ",s).strip()
    return s or None

def normalize_reporters(values):
    result=set()
    for value in values:
        hits=reporter_hits(value.strip())
        if len(hits)!=1 or hits[0][:2]!=(0,len(value.strip())):raise ValueError("unsupported_or_partial_reporter")
        result.add(hits[0][3])
    return sorted(result)

def audit_groups(groups,reviewed=None):
    """Share only exactly matching reporter sets; no transitive, fuzzy or name-only merge."""
    reviewed=reviewed or {}
    by_key=defaultdict(list);out={}
    if len({g["group_id"] for g in groups})!=len(groups):raise ValueError("duplicate_group_id")
    for g in groups:
        gid=g["group_id"];name=normalize_name(g.get("case_name"));reporters=normalize_reporters(g.get("reporters",[]))
        key="|".join(reporters) if reporters else None
        out[gid]={"group_id":gid,"normalized_name":name,"reporters":reporters,"cluster_id":None,
                  "target_case_id":None,"status":"UNRESOLVED","reason":"no_reporter" if not key else "candidate_reporter_set"}
        if key:by_key[key].append(gid)
    # Overlapping but nonidentical sets can imply disagreement; do not merge or assign IDs.
    reverse=defaultdict(set)
    for key,ids in by_key.items():
        for rep in out[ids[0]]["reporters"]:reverse[rep].add(key)
    for key,ids in sorted(by_key.items()):
        names={out[i]["normalized_name"] for i in ids if out[i]["normalized_name"]}
        conflict=len(names)>1 or any(len(reverse[r])>1 for r in out[ids[0]]["reporters"])
        for gid in ids:
            if conflict:out[gid].update(status="REVIEW_CONFLICT",reason="reporter_or_name_disagreement")
            else:out[gid].update(cluster_id="CLUSTER_"+sha(key)[:24],status="INTERNAL_CLUSTER",reason="exact_reporter_set_not_verified_identity")
    # A reviewer-attested external identity is opt-in and must be linked to the exact reporter key.
    # Conflicting target IDs across members of a cluster invalidate the reviewed assertion.
    for gid,r in reviewed.items():
        if gid not in out:raise ValueError("review_group_not_found")
        target=r.get("target_case_id")
        if not all(isinstance(r.get(k),str) and r[k].strip() for k in ("target_case_id","reviewer","evidence_ref")):raise ValueError("identity_review_evidence_required")
        if out[gid]["status"]!="INTERNAL_CLUSTER" or normalize_reporters(r.get("reporters",[]))!=out[gid]["reporters"]:raise ValueError("identity_review_not_supported")
        out[gid].update(target_case_id=target,status="REVIEWER_ATTESTED_IDENTITY",reason="explicit_review_not_independent_certification")
    for key,ids in by_key.items():
        targets={out[i]["target_case_id"] for i in ids if out[i]["target_case_id"]}
        if len(targets)>1:
            for i in ids:out[i].update(cluster_id=None,target_case_id=None,status="REVIEW_CONFLICT",reason="reviewed_identity_disagreement")
    return [out[g["group_id"]] for g in groups]

def pair_report(rows,pairs):
    by_id={r["group_id"]:r for r in rows};tp=fp=fn=tn=abstain=0;errors=[];seen=set()
    for p in pairs:
        a,b=p["left"],p["right"];same=p["same_identity"]
        if a==b or type(same) is not bool or a not in by_id or b not in by_id or tuple(sorted((a,b))) in seen:
            raise ValueError("invalid_gold_pair")
        seen.add(tuple(sorted((a,b))))
        x,y=by_id[a],by_id[b];merge=bool(x["cluster_id"] and x["cluster_id"]==y["cluster_id"])
        if x["cluster_id"] is None or y["cluster_id"] is None:abstain+=1
        if merge and same:tp+=1
        elif merge:fp+=1;errors.append({**p,"error":"false_merge"})
        elif same:fn+=1;errors.append({**p,"error":"missed_merge_or_abstention"})
        else:tn+=1
    precision=tp/(tp+fp) if tp+fp else None;recall=tp/(tp+fn) if tp+fn else None
    return {"pairs":len(pairs),"true_positive":tp,"false_merge":fp,"missed_merge":fn,"true_negative":tn,
            "abstained_pairs":abstain,"precision":precision,"recall":recall,
            "f1":2*precision*recall/(precision+recall) if precision is not None and recall is not None and precision+recall else None,"errors":errors,
            "note":"Pair metrics measure internal clustering, not verified legal identity."}
