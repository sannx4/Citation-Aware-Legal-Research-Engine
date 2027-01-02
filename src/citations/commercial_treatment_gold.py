"""Exact treatment target gold, two-reviewer agreement, baseline regression comparison."""
from __future__ import annotations
from collections import Counter,defaultdict
import re
from src.citations.commercial_annotation import ACTORS,TREATMENTS,_align_pattern
from src.citations.commercial_span_detector import sha
from src.citations.commercial_treatment_scope import analyze
POLARITIES={"NONE","AFFIRMED","NEGATED","CONDITIONAL","UNCERTAIN"}
STRONG=TREATMENTS-{"REFERRED_TO","UNKNOWN"}

def target_key(r):return (r["target_start"],r["target_end"])
def label_key(r):return (*target_key(r),r["actor"],r["treatment"],r["polarity"],r.get("predicate_start"),r.get("predicate_end"))
def check_events(text,events):
    keys=set()
    for r in events:
        a,b=target_key(r)
        if any(type(i) is not int for i in (a,b)) or not 0<=a<b<=len(text) or text[a:b]!=r["target_text"]:raise ValueError("invalid_gold_target")
        if (a,b) in keys:raise ValueError("duplicate_gold_target")
        keys.add((a,b))
        if r["actor"] not in ACTORS or r["treatment"] not in TREATMENTS or r["polarity"] not in POLARITIES:raise ValueError("invalid_gold_label")
        x,y=r.get("predicate_start"),r.get("predicate_end")
        if x is not None or y is not None:
            if type(x) is not int or type(y) is not int or not 0<=x<y<=len(text) or text[x:y]!=r.get("predicate"):raise ValueError("invalid_gold_predicate")
        elif r.get("predicate") is not None:raise ValueError("missing_gold_predicate_offsets")
        if r["treatment"] in STRONG and (r["polarity"]!="AFFIRMED" or r["actor"]=="UNKNOWN" or x is None):raise ValueError("unsupported_strong_gold")
        if r.get("target_case_id") and not r.get("target_evidence_ref"):raise ValueError("target_identity_evidence_required")
    return keys

def validate(rows,synthetic):
    ids=set();families={};hashes={};counts=Counter();agreement=[]
    if not rows:raise ValueError("empty_treatment_gold")
    for d in rows:
        text=d["text"];did=d["document_id"];split=d["split"];fam=d["family_id"]
        if not isinstance(text,str) or not text or len(text)>2_000_000 or d["text_sha256"]!=sha(text) or not did or not fam or split not in {"train","dev","test"} or d["synthetic"] is not synthetic:raise ValueError("invalid_gold_document")
        if did in ids or fam in families and families[fam]!=split or d["text_sha256"] in hashes and hashes[d["text_sha256"]]!=split:raise ValueError("treatment_gold_split_leakage")
        ids.add(did);families[fam]=split;hashes[d["text_sha256"]]=split;counts[split]+=1
        check_events(text,d["events"])
        if not synthetic:
            if not all(d.get(k) for k in ("source_ref","pdf_sha256","document_version_id")) or type(d.get("page_index")) is not int:raise ValueError("gold_provenance_required")
            reviews=d.get("reviews",[])
            if len(reviews)!=2 or len({r.get("reviewer") for r in reviews})!=2 or not all(r.get("reviewer") and r.get("evidence_ref") for r in reviews):raise ValueError("two_real_reviewers_required")
            if not d.get("adjudicator") or d["adjudicator"] in {r["reviewer"] for r in reviews} or not d.get("adjudication_evidence_ref"):raise ValueError("independent_adjudicator_required")
            a,b=[{label_key(e) for e in r["events"]} for r in reviews]
            for r in reviews:check_events(text,r["events"])
            agreement.append({"document_id":did,"exact_agreement_f1":2*len(a&b)/(len(a)+len(b)) if a or b else None,
                              "reviewer_1_only":sorted(a-b,key=str),"reviewer_2_only":sorted(b-a,key=str)})
    return {"splits":dict(counts),"reviewer_status":"REVIEWER_ATTESTED" if agreement else "PENDING_TWO_REAL_REVIEWERS","reviewer_agreement":agreement}

def baseline(d):
    from src.citations import citation_treatment as base
    if getattr(base,"DETECTOR_VERSION",None)!="1.6.0":raise ValueError("baseline_v1_6_required")
    text=d["text"];events=d["events"];out=[]
    raw=base.process_chunk({"text":text,"chunk_id":"baseline","document_id":d["document_id"],"section_type":d.get("section_type","")})
    for idx,r in enumerate(raw):
        mention=r.get("citation_text","")
        hits=list(re.finditer(_align_pattern(mention),text,re.I)) if mention.strip() else []
        # Atomic legacy mention may be part of the annotated group. Only unique
        # exact alignment is credited; unaligned output counts as false positive.
        keys={target_key(e) for e in events for m in hits if e["target_start"]<=m.start()<m.end()<=e["target_end"]}
        key=next(iter(keys)) if len(hits)==1 and len(keys)==1 else (-idx-1,-idx-1)
        out.append({"target_start":key[0],"target_end":key[1],"actor":r.get("treatment_actor","UNKNOWN"),
                    "treatment":r.get("treatment","UNKNOWN"),"is_judicial_treatment":bool(r.get("is_judicial_treatment")),
                    "target_text":mention})
    return out

def metric(g,p):
    tp=len(g&p);fp=len(p-g);fn=len(g-p)
    precision=tp/(tp+fp) if tp+fp else None;recall=tp/(tp+fn) if tp+fn else None
    return {"tp":tp,"fp":fp,"fn":fn,"precision":precision,"recall":recall,"f1":2*tp/(2*tp+fp+fn) if tp+fp+fn else None}
def evaluate(rows,predict,split):
    gold={k:set() for k in ("actor","treatment","joint","judicial")};pred={k:set() for k in gold}
    errors=[];unsafe=0;selected=0;polarity_gold=set();polarity_pred=set();predicate_gold=set();predicate_pred=set();has_polarity=False
    for d in rows:
        if d["split"]!=split:continue
        selected+=1;did=d["document_id"];expected=d["events"];actual=predict(d)
        eg={target_key(e):e for e in expected}
        def add(dest,r):
            k=(did,*target_key(r));a=r["actor"];t=r["treatment"]
            dest["actor"].add((*k,a));dest["treatment"].add((*k,t));dest["joint"].add((*k,a,t))
            if (r.get("is_judicial_treatment",a=="COURT" and t in STRONG)):dest["judicial"].add((*k,t))
        for r in expected:
            add(gold,r)
            key=(did,*target_key(r))
            polarity_gold.add((*key,r["polarity"]))
            if r.get("predicate_start") is not None:predicate_gold.add((*key,r["predicate_start"],r["predicate_end"]))
        for r in actual:
            add(pred,r);e=eg.get(target_key(r))
            key=(did,*target_key(r))
            if "polarity" in r:
                has_polarity=True;polarity_pred.add((*key,r["polarity"]))
                if r.get("predicate_start") is not None:predicate_pred.add((*key,r["predicate_start"],r["predicate_end"]))
            if r.get("is_judicial_treatment") and (not e or e["actor"]!="COURT" or e["treatment"] not in STRONG or r["treatment"]!=e["treatment"]):
                unsafe+=1
        g={(target_key(r),r["actor"],r["treatment"]) for r in expected};p={(target_key(r),r["actor"],r["treatment"]) for r in actual}
        if g!=p:errors.append({"document_id":did,"missing":sorted(g-p,key=str),"extra":sorted(p-g,key=str)})
    if not selected:raise ValueError("empty_selected_split")
    out={k:metric(gold[k],pred[k]) for k in gold}
    for k in ("actor","treatment"):
        out[k+"_classes"]={label:metric({r for r in gold[k] if r[-1]==label},{r for r in pred[k] if r[-1]==label}) for label in sorted({r[-1] for r in gold[k]|pred[k]})}
    return {"documents":selected,**out,"polarity":metric(polarity_gold,polarity_pred) if has_polarity else None,
            "predicate_offsets":metric(predicate_gold,predicate_pred) if has_polarity else None,
            "unsafe_judicial_predictions":unsafe,"unsafe_count_note":"Includes non-neutral court predictions not aligned to affirmed judicial gold, including unaligned legacy targets.", "errors":errors}
def candidate(d):return analyze(d["text"],d["document_id"])
