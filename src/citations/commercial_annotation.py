"""Annotation contract and exact-span evaluation. No fake reviewer agreement."""
from __future__ import annotations
from collections import Counter,defaultdict
import hashlib,json,re
from pathlib import Path
from src.citations.commercial_span_detector import detect,sha

STRATA={"name_only","reporter_only","parallel_reporters","ocr_artifact","multi_case","lookalike","short_form","line_wrap","ordinary"}
KINDS={"CASE_NAME","REPORTER"}
ACTORS={"COURT","PARTY","QUOTED_AUTHORITY","UNKNOWN"}
TREATMENTS={"REFERRED_TO","FOLLOWED","RELIED_ON","APPROVED","DISTINGUISHED","DOUBTED","OVERRULED","DISAPPROVED","UNKNOWN"}

def read_jsonl(path):
    with Path(path).open(encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]
def span_key(s):return (s["kind"],s["start_char"],s["end_char"])
def annotation_key(s):
    return (*span_key(s),s["actor"],s["treatment"],s.get("target_case_id"),s.get("target_evidence_ref"),
            tuple(s["proposition_span"]) if s.get("proposition_span") else None)

def validate_spans(text,spans):
    seen=set()
    for s in spans:
        a,b=s["start_char"],s["end_char"]
        if (type(a) is not int or type(b) is not int or not 0<=a<b<=len(text)
            or text[a:b]!=s["text"] or s["kind"] not in KINDS or s["actor"] not in ACTORS
            or s["treatment"] not in TREATMENTS):raise ValueError("invalid_gold_span")
        if span_key(s) in seen:raise ValueError("duplicate_gold_span")
        seen.add(span_key(s))
        if s.get("target_case_id") and not s.get("target_evidence_ref"):raise ValueError("target_requires_evidence")
        p=s.get("proposition_span")
        if p is not None:
            if len(p)!=2 or any(type(i) is not int for i in p) or not 0<=p[0]<p[1]<=len(text):raise ValueError("invalid_proposition_span")
            if s["actor"]=="UNKNOWN" and s["treatment"] not in {"UNKNOWN","REFERRED_TO"}:raise ValueError("unknown_actor_strong_treatment")
        elif s["treatment"] not in {"REFERRED_TO","UNKNOWN"}:raise ValueError("strong_treatment_requires_proposition")
    return seen

def validate_dataset(rows,synthetic=True):
    ids=set();families={};hashes={};splits=Counter()
    for d in rows:
        did=d["document_id"];family=d["family_id"];split=d["split"];text=d["text"]
        if (not isinstance(text,str) or not text or len(text)>2_000_000 or not did or not family
            or split not in {"train","dev","test"} or d.get("synthetic") is not synthetic
            or d.get("text_sha256")!=sha(text) or not d.get("strata") or not set(d["strata"])<=STRATA):
            raise ValueError("invalid_gold_document")
        if did in ids or family in families and families[family]!=split or d["text_sha256"] in hashes and hashes[d["text_sha256"]]!=split:
            raise ValueError("duplicate_or_split_leakage")
        ids.add(did);families[family]=split;hashes[d["text_sha256"]]=split;splits[split]+=1
        validate_spans(text,d["spans"])
        if not synthetic:
            if not all(d.get(k) for k in ("source_ref","document_version_id","pdf_sha256")) or type(d.get("page_index")) is not int:
                raise ValueError("real_provenance_required")
            reviews=d.get("reviews",[])
            if len(reviews)!=2 or len({r.get("reviewer") for r in reviews})!=2 or not all(r.get("reviewer") and r.get("evidence_ref") for r in reviews):
                raise ValueError("two_distinct_reviewers_required")
            for r in reviews:validate_spans(text,r["spans"])
            if not d.get("adjudicator") or d["adjudicator"] in {r["reviewer"] for r in reviews} or not d.get("adjudication_evidence_ref"):
                raise ValueError("independent_adjudication_required")
    if not rows:raise ValueError("empty_gold_dataset")
    return dict(splits)

def agreement(rows):
    results=[]
    for d in rows:
        reviews=d.get("reviews",[])
        if len(reviews)!=2:continue
        a,b=[set(annotation_key(s) for s in r["spans"]) for r in reviews]
        results.append({"document_id":d["document_id"],"reviewers":[r["reviewer"] for r in reviews],
                        "common":len(a&b),"reviewer_1_only":[list(x) for x in sorted(a-b,key=str)],
                        "reviewer_2_only":[list(x) for x in sorted(b-a,key=str)],
                        "exact_agreement_f1":2*len(a&b)/(len(a)+len(b)) if len(a)+len(b) else None})
    return {"status":"REVIEWER_ATTESTED" if results else "PENDING_TWO_REAL_REVIEWERS","documents":len(results),"disagreements":results}

def _align_pattern(mention):
    parts=re.split(r"\s+v\.\s+",mention,flags=re.I)
    def piece(t):return r"\s+".join(re.escape(x) for x in t.split())
    if len(parts)==2:return piece(parts[0])+r"\s+(?:v\.?|vs\.?|versus)\s+"+piece(parts[1])
    return piece(mention)

def baseline_predict(text):
    """Run actual local v1.6 process_chunk, align predictions without fuzzy guessing.
    Unalignable or nonunique predictions stay explicit errors, never dropped.
    """
    from src.citations import citation_treatment as base
    if getattr(base,"DETECTOR_VERSION",None)!="1.6.0":raise ValueError("baseline_v1_6_required")
    result=base.process_chunk({"document_id":"BENCHMARK","chunk_id":"BENCHMARK","text":text})
    sentences=base.split_sentences(text);mapped={};cursor=0
    for i,sentence in enumerate(sentences):
        pattern=r"\s+".join(re.escape(w) for w in sentence.split())
        m=re.search(pattern,text[cursor:],re.I)
        if m:
            a=cursor+m.start();b=cursor+m.end();mapped[i]=(a,b);cursor=b
    preds=[]
    for r in result:
        mention=r["citation_text"];kind="CASE_NAME" if re.search(r"\s+v\.\s+",mention,re.I) else "REPORTER"
        window=mapped.get(r["sentence_index"])
        found=[]
        if window and mention:
            offset,end=window
            found=list(re.finditer(r"(?<!\w)"+_align_pattern(mention)+r"(?!\w)",text[offset:end],re.I))
        if len(found)==1:
            start=window[0]+found[0].start();end=window[0]+found[0].end()
            preds.append({"kind":kind,"start_char":start,"end_char":end,"text":text[start:end]})
        else:preds.append({"kind":kind,"start_char":None,"end_char":None,"text":mention,
                           "alignment_issue":"ambiguous_or_unalignable_baseline_mention"})
    return preds

def scores(c):
    tp,fp,fn=c["tp"],c["fp"],c["fn"];p=tp/(tp+fp) if tp+fp else None;r=tp/(tp+fn) if tp+fn else None
    return {"tp":tp,"fp":fp,"fn":fn,"precision":p,"recall":r,"f1":2*p*r/(p+r) if p is not None and r is not None and p+r else (0.0 if tp+fp and tp+fn else None)}

def evaluate(rows,predict,split="test"):
    aggregate=Counter(); strata=defaultdict(Counter);kinds=defaultdict(Counter);errors=[];selected=[d for d in rows if d["split"]==split]
    if not selected:raise ValueError("empty_selected_split")
    for d in selected:
        expected={span_key(s):s for s in d["spans"]};found=set();local=Counter()
        predicted=predict(d["text"])
        for s in predicted:
            key=span_key(s);a,b=s.get("start_char"),s.get("end_char")
            aligned=type(a) is int and type(b) is int and 0<=a<b<=len(d["text"]) and d["text"][a:b]==s["text"]
            if aligned and key in expected and key not in found:status="tp";found.add(key)
            else:
                status="fp"
                overlaps=aligned and any(max(a,x[1])<min(b,x[2]) for x in expected)
                category="unaligned" if not aligned else "duplicate" if key in found else "boundary_or_kind" if overlaps else "spurious"
                errors.append({"document_id":d["document_id"],"category":category,"prediction":s})
            local[status]+=1;kinds[s["kind"]][status]+=1
        for key in expected.keys()-found:
            local["fn"]+=1;kinds[key[0]]["fn"]+=1
            errors.append({"document_id":d["document_id"],"category":"missed","gold":expected[key]})
        aggregate.update(local)
        for st in set(d["strata"]):strata[st].update(local)
    return {"split":split,"documents":len(selected),"overall":scores(aggregate),"strata":{k:scores(v) for k,v in sorted(strata.items())},
            "kinds":{k:scores(v) for k,v in sorted(kinds.items())},"errors":errors,
            "note":"Exact start/end/kind; unmatched baseline mentions count as FP. Strata may overlap."}
