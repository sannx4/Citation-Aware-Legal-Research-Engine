"""Conservative exact-span extractor. No automatic treatment or legal identity assertions."""
from __future__ import annotations
import hashlib,re
from bisect import bisect_right

VERSION="commercial-span-1.0.0"
# Each pattern is kept separate, so reporter-only spans remain identifiable.
REPORTERS=[
 ("SCC_SUPP",r"(?<!\w)\(?\d{4}\)?[ \t]+Supp\.?[ \t]*\([ \t]*\d{1,2}[ \t]*\)[ \t]+S[ \t]*C[ \t]*C[ \t]+\d{1,6}(?!\w)"),
 ("SCC_ONLINE",r"(?<!\w)\d{4}[ \t]+S[ \t]*C[ \t]*C[ \t]+OnLine[ \t]+[A-Z]{2,12}[ \t]+\d{1,7}(?!\w)"),
 ("SCC",r"\(\d{4}\)[ \t]*\d{1,2}[ \t]+S[ \t]*C[ \t]*C[ \t]+\d{1,6}(?!\w)"),
 ("AIR",r"(?<!\w)AIR[ \t]+\d{4}[ \t]+[A-Z&]{2,12}[ \t]+\d{1,6}(?!\w)"),
 ("INSC",r"(?<!\w)\d{4}[ \t]+INSC[ \t]+\d{1,7}(?!\w)"),
 ("SCR",r"(?<!\w)\[?\d{4}\]?[ \t]+\(?\d{1,2}\)?[ \t]+SCR[ \t]+\d{1,6}(?!\w)"),
 ("SCR",r"\(\d{4}\)[ \t]+\d{1,2}[ \t]+SCR[ \t]+\d{1,6}(?!\w)"),
 ("CRILJ",r"(?<!\w)\d{4}[ \t]+Cri\.?[ \t]+L\.?J\.?[ \t]+\d{1,6}(?!\w)"),
 ("MANU",r"(?<!\w)MANU/[A-Z]{2,12}/\d{1,6}/\d{4}(?!\w)"),
 ("NEUTRAL",r"(?<!\w)\d{4}:[A-Z]{2,12}:\d{1,7}(?!\w)"),
]
RXS=[(kind,re.compile(pattern,re.I)) for kind,pattern in REPORTERS]
CONNECTOR=re.compile(r"(?<!\w)(?:v\.?|vs\.?|versus)(?!\w)",re.I)
# Words with internal apostrophe/hyphen and initial chains. Periods after Ltd./initials
# can remain inside the name; an ordinary terminal full stop is not swallowed.
WORD=re.compile(r"[A-Za-z](?:[A-Za-z'’\-]*[A-Za-z])?(?:\.[A-Za-z])+(?:\.)?|[A-Za-z][A-Za-z'’\-]*\.|[A-Za-z][A-Za-z'’\-]*|&")
ABBR={"ltd.","pvt.","co.","inc.","corp.","m/s.","dr.","mr.","mrs.","ms.","st.","anr.","ors.","no.","smt."}
LOWER={"of","and","the","for","in","on","through","by","at","de","van","der"}
STOP={"court" ,"held","observed","submitted","stated","referred","relied","decided","reported","distinguished","followed","judgment","judgement","decision","case","principle","bench","counsel","wherein","which","while","that","was","were","is","are","instructive","said","noted","quoted"}
# Court/Bench may be a party name; explicit boundary language is checked below.
LEFT_STOP={"further","recently","secondly","lastly","indeed","however","therefore","accordingly","reference","reliance","placing","invoking","the","in","upon","on","of","to","by","from","as","and","judgment","judgement","decision","case","held","reported","counsel","this","that","see","vide","refer","cited"}
TAIL=re.compile(r"(?i)\b(?:wherein|where|which|held|observed|reported|decided|and\s+(?:another|other|the)\s+(?:case|decision|judgment)|in\s+(?:view|support|which|the\s+case)|a\s+(?:learned|three|division)|the\s+(?:hon.?ble|court|apex|supreme|high\s+court)|is\s+that|to\s+hold|for\s+the\s+proposition)\b")

def sha(s):return hashlib.sha256(s.encode("utf-8")).hexdigest()
def normalized_reporter(kind,value):
    s=" ".join(value.upper().split())
    s=re.sub(r"S\s*C\s*C","SCC",s)
    s=re.sub(r"SUPP\s*\.","SUPP",s)
    s=re.sub(r"\(\s*","(",s);s=re.sub(r"\s*\)",")",s)
    if kind=="SCC_SUPP":
        s=re.sub(r"^\((\d{4})\)",r"\1",s)
        s=re.sub(r"SUPP\s*\(","SUPP (",s)
    if kind=="SCC":s=re.sub(r"^\((\d{4})\)\s*",r"(\1) ",s)
    if kind=="CRILJ":s=re.sub(r"\bCRI\.?\s+L\.?J\.?\s+","CRI LJ ",s)
    return s

def reporter_hits(text):
    results=[]
    for kind,rx in RXS:
        for m in rx.finditer(text):
            # neutral headers alone are still candidates; no target resolution.
            if m.start()>0 and text[m.start()-1].isdigit():continue
            results.append((m.start(),m.end(),kind,normalized_reporter(kind,m.group())))
    accepted=[]
    for r in sorted(results,key=lambda x:(x[0],-(x[1]-x[0]),x[2])):
        if not accepted or accepted[-1][1]<=r[0]:accepted.append(r)
    return sorted(accepted)

def _word_kind(token):
    low=token.lower()
    if token=="&":return "join"
    if low in LOWER:return "join"
    if low in ABBR or re.fullmatch(r"(?:[A-Z]\.)+",token) or re.fullmatch(r"[A-Z](?:\.[A-Z])+\.?",token):return "name"
    if token.endswith("."):return "terminal" if token[0].isupper() else "stop"
    if not token[0].isupper():return "stop"
    return "name"

def _left(text,connector):
    end=connector.start()
    if end==0 or not text[end-1].isspace():return None
    # No crossing hard paragraph, list or sentence boundaries. Whitespace between tokens may be a line wrap.
    start=max(0,end-200)
    # We handle initial/abbreviation punctuation via token inspection instead of blindly splitting all dots.
    hard=list(re.finditer(r"\n[ \t]*\n|[;:!?(),]",text[start:end]))
    if hard:start+=hard[-1].end()
    prefix_matches=list(re.finditer(r"(?i)\b(?:(?:court|judge|bench)\s+in|(?:decision|judg(?:e)?ment|case|principles?|ratios?|observations?)\s+(?:in|of|as))\s+",text[start:end]))
    if prefix_matches:start+=prefix_matches[-1].end()
    raw=text[start:end];tokens=list(WORD.finditer(raw));pos=len(raw.rstrip());chosen=[]
    for m in reversed(tokens):
        if raw[m.end():pos].strip():break
        t=m.group();k=_word_kind(t)
        if k=="stop" or k=="terminal":break
        if t.lower() in LEFT_STOP and (not chosen or t.lower() not in LOWER):break
        chosen.append(m);pos=m.start()
    if not chosen:return None
    chosen.reverse()
    # Strip discourse prefixes, but retain 'The' if it is part of a party name.
    while len(chosen)>1 and chosen[0].group().lower() in LEFT_STOP and chosen[0].group()!="The":
        chosen.pop(0)
    if not chosen or not any(_word_kind(x.group())=="name" for x in chosen):return None
    a=start+chosen[0].start();b=start+chosen[-1].end()
    if b<=a or len(text[a:b])>150:return None
    return a,b

def _right(text,connector,reporters):
    start=connector.end()
    if start>=len(text) or not text[start].isspace():return None
    while start<len(text) and text[start] in " \t\r\n":
        if text[start:start+2]=="\n\n":return None
        start+=1
    close=min(len(text),start+200)
    for a,_,_,_ in reporters:
        if start<=a<close:close=a;break
    fragment=text[start:close]
    stop=TAIL.search(fragment)
    if stop:fragment=fragment[:stop.start()]
    tokens=list(WORD.finditer(fragment));pos=0;chosen=[]
    for m in tokens:
        gap=fragment[pos:m.start()]
        if gap.strip() or re.search(r"\n[ \t]*\n",gap):break
        t=m.group();k=_word_kind(t)
        if k=="stop":break
        if chosen and t.lower().rstrip(".") in STOP and t.lower().rstrip(".")!="court":break
        if k=="terminal":
            chosen.append((m,m.end()-1));break
        chosen.append((m,m.end()));pos=m.end()
    while chosen and _word_kind(chosen[-1][0].group())=="join":chosen.pop()
    if not chosen or not any(_word_kind(m.group()) in {"name","terminal"} for m,_ in chosen):return None
    end=start+chosen[-1][1]
    if end<=start or end-start>150:return None
    return start,end

def sentence_spans(text):
    """Native offsets; do not drop short sentences or rewrite abbreviations."""
    ends=[];start=0
    for m in re.finditer(r"[.!?](?=\s|$)|\n[ \t]*\n+",text):
        token=m.group()
        if token==".":
            before=text[max(start,m.start()-20):m.end()]
            word=re.search(r"(?:[A-Za-z]\.){2,}$|[A-Za-z]+\.$",before)
            if word:
                w=word.group()
                if w.lower() in ABBR|{"v.","vs.","no.","nos.","supp.","ibid.","cri.","j.","jj."} or re.fullmatch(r"(?:[A-Z]\.)+",w):
                    continue
        if token.startswith("\n"):end=m.start();next_start=m.end()
        else:end=m.end();next_start=end
        a=start;b=end
        while a<b and text[a].isspace():a+=1
        while b>a and text[b-1].isspace():b-=1
        if a<b:ends.append((a,b))
        start=next_start
    a=start;b=len(text)
    while a<b and text[a].isspace():a+=1
    while b>a and text[b-1].isspace():b-=1
    if a<b:ends.append((a,b))
    return [{"sentence_index":i,"start_char":a,"end_char":b,"text":text[a:b]} for i,(a,b) in enumerate(ends)]

def detect(text,document_id="fixture",surface_id="page"):
    if not isinstance(text,str) or len(text)>2_000_000:raise ValueError("invalid_or_oversize_text")
    reporters=reporter_hits(text);rows=[];sentences=sentence_spans(text);sentence_starts=[x["start_char"] for x in sentences];text_sha=sha(text)
    def row(a,b,kind,normalized,**extra):
        key=sha(f"{document_id}\0{surface_id}\0{a}\0{b}\0{kind}\0{text_sha}")
        i=bisect_right(sentence_starts,a)-1
        sentence_index=i if i>=0 and b<=sentences[i]["end_char"] else None
        return {"span_id":"CIT_"+key[:24],"start_char":a,"end_char":b,"text":text[a:b],
                "kind":kind,"normalized":normalized,"target_case_id":None,"identity_status":"UNVERIFIED",
                "detector_version":VERSION,"sentence_index":sentence_index,**extra}
    for a,b,code,norm in reporters:rows.append(row(a,b,"REPORTER",norm,reporter_type=code))
    for m in CONNECTOR.finditer(text):
        l=_left(text,m);r=_right(text,m,reporters)
        if not l or not r:continue
        a=l[0];b=r[1]
        # One-letter names and comparisons such as "Vitamin C v. D" need review, not invention.
        left=text[l[0]:l[1]];right=text[r[0]:r[1]]
        if len(left.strip())<2 or len(right.strip())<2:continue
        # If OCR/footnote digits abut the party, retain the exact letters and flag ambiguity.
        footnote=bool(re.match(r"[0-9¹²³⁴⁵⁶⁷⁸⁹⁰]",text[b:]))
        rows.append(row(a,b,"CASE_NAME"," ".join(left.split())+" v. "+" ".join(right.split()),
                        left=left,right=right,footnote_adjacent=footnote))
    # Never deduplicate occurrences across distinct offsets.
    return sorted(rows,key=lambda x:(x["start_char"],x["end_char"],x["kind"]))

def group_mentions(text,spans):
    """Group explicit adjacent names/reporters, no grouping across competing name or prose."""
    groups=[];last=None
    def new(s):
        return {"group_id":"GRP_"+s["span_id"][4:],"span_ids":[s["span_id"]],"start_char":s["start_char"],"end_char":s["end_char"],
                "sentence_index":s["sentence_index"],"case_name":s["normalized"] if s["kind"]=="CASE_NAME" else None,
                "reporters":[s["normalized"]] if s["kind"]=="REPORTER" else [],"identity_status":"UNVERIFIED"}
    for s in spans:
        if last and s["start_char"]>=last["end_char"] and last["sentence_index"] is not None and s["sentence_index"]==last["sentence_index"]:
            gap=text[last["end_char"]:s["start_char"]]
            # Standalone reporter lists without a name are not assumed parallel.
            first=last["case_name"] and not last["reporters"]
            parallel=last["case_name"] and bool(last["reporters"]) and bool(re.fullmatch(r"\s*[:=]\s*",gap))
            if s["kind"]=="REPORTER" and ((first and re.fullmatch(r"[ \t]*(?:[0-9¹²³⁴⁵⁶⁷⁸⁹⁰]{1,3}[ \t]*)?[,:(\[ ]*(?:(?i:reported\s+(?:in|as))\s*)?",gap)) or parallel):
                last["span_ids"].append(s["span_id"]);last["reporters"].append(s["normalized"]);last["end_char"]=s["end_char"];continue
        last=new(s);groups.append(last)
    return groups
