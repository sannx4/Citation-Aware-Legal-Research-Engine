"""Target-local treatment candidates, not dispositive legal status.
Uses exact native offsets; declines ambiguous, hypothetical and remote triggers."""
from __future__ import annotations
import re
from src.citations.commercial_span_detector import detect,group_mentions,sentence_spans,sha
from src.preprocessing.commercial_segmentation import HEADING,HEADINGS,PARTY

VERSION="commercial-treatment-1.0.0"
VERBS={
 "FOLLOWED":r"follow(?:s|ed|ing)?",
 "RELIED_ON":r"rel(?:y|ies|ied|ying)\s+(?:on|upon)",
 "APPROVED":r"approv(?:e|es|ed|ing)",
 "DISTINGUISHED":r"distinguish(?:es|ed|ing)?",
 "DOUBTED":r"doubt(?:s|ed|ing)?",
 "OVERRULED":r"overrul(?:e|es|ed|ing)",
 "DISAPPROVED":r"disapprov(?:e|es|ed|ing)"
}
TRIGGER=re.compile(r"(?<!\w)(?:"+ "|".join(f"(?P<{k}>{v})" for k,v in VERBS.items())+r")(?!\w)",re.I)
NEGATION=re.compile(r"\b(?:no|not|never|cannot|can\s+not|neither|nor|without|decline[sd]?\s+to|refus(?:e|es|ed)\s+to|fail(?:s|ed)?\s+to)\b",re.I)
CONDITIONAL=re.compile(r"\b(?:if|unless|whether|would|could|may|might|should|must|can|ought|assuming|suppose|provided\s+that|propose\s+to)\b",re.I)
COURT_VOICE=re.compile(r"\b(?:we|this\s+court|i)\s+(?:hereby\s+|therefore\s+|accordingly\s+|respectfully\s+|expressly\s+)?(?:find|hold|consider|conclude|agree|follow|rely|approve|distinguish|doubt|overrule|disapprove|adopt)\b",re.I)
CURRENT_SUBJECT=re.compile(r"\b(?:we|this\s+court|i)\s+(?:(?:hereby|therefore|accordingly|respectfully|expressly)\s+)?$",re.I)
PARTY_SUBJECT=re.compile(r"\b(?:counsel(?:\s+for\s+the\s+\w+)?|the\s+(?:petitioner|respondent|appellant|defendant|prosecution))(?:\s+has)?\s*$",re.I)
REPORTED=re.compile(r"\b(?:(?:the\s+)?(?:trial\s+court|court\s+below|lower\s+court|appellate\s+court|supreme\s+court|high\s+court|earlier\s+bench|previous\s+bench|that\s+court)|the\s+(?:judgment|decision)\s+(?:in|of))\b.{0,140}\b(?:held|observed|stated|said|followed|relied|approved|distinguished|doubted|overruled|disapproved)\b",re.I)
PARTY_REPORT=re.compile(r"\b(?:(?:learned\s+)?counsel|advocate|(?:the\s+)?(?:petitioner|respondent|appellant|defendant|prosecution))\b.{0,100}\b(?:submits?|submitted|argues?|argued|contends?|contended|said|says|urges?|urged|claims?|claimed|asserts?|asserted)\b|\bit\s+(?:is|was)\s+(?:argued|submitted|contended|urged)\b",re.I)
INTRO_QUOTE=re.compile(r"\b(?:held|observed|stated|said|quoted|reproduced|extracted)\b[^:\n]{0,150}:\s*$",re.I)
TRANSITION=re.compile(r"^\s*(?:\d+\.\s*)?(?:having\s+(?:heard|considered)\b.{0,100},\s*)?(?:we|this\s+court|i)\s+(?:find|hold|consider|conclude|agree|follow|rely|approve|distinguish|doubt|overrule|disapprove)\b",re.I)

def quote_depth(text):
    """Depth at every char, with nested typographic and straight quotes.
    Unclosed delimiters intentionally keep subsequent text in quote scope."""
    stack=[];depth=[]
    for i,c in enumerate(text):
        depth.append(len(stack))
        prev=text[i-1] if i else "";nxt=text[i+1] if i+1<len(text) else ""
        if c in "“‘":
            if c=="‘" and prev.isalnum() and nxt.isalnum():continue
            stack.append("”" if c=="“" else "’")
        elif c in "”’":
            if c=="’" and prev.isalnum() and nxt.isalnum():continue
            if stack and stack[-1]==c:stack.pop()
        elif c=='"' or c=="'" and not(prev.isalnum() and nxt.isalnum()):
            # Straight single quote is a delimiter only if opening punctuation or matching close.
            if stack and stack[-1]==c:stack.pop()
            elif c=='"' or nxt.isalnum():stack.append(c)
    depth.append(len(stack));return depth

def clause_bounds(text,a,b):
    # Hard clauses stop at semicolon, newline paragraph, or independent conjunction
    # with an explicit actor. A comma alone does not split a reporter group.
    bounds=[0,len(text)]
    for m in re.finditer(r";|\n[ \t]*\n+|,\s*(?=(?:but|whereas|while|and)\s+(?:we|I|this\s+court|(?:the\s+)?(?:petitioner|respondent|counsel))\b)",text,re.I):
        if m.end()<=a:bounds[0]=m.end()
        elif m.start()>=b:bounds[1]=m.start();break
    return tuple(bounds)

def actor_for(text,start,end,depth):
    if any(depth[i] for i in range(start,end)):return "QUOTED_AUTHORITY","quotation_scope"
    # Section state is inherited only up to the last explicit heading.
    headings=[m for m in HEADING.finditer(text,0,start)]
    heading=headings[-1] if headings else None
    section=HEADINGS.get(heading[1].lower(),"UNKNOWN") if heading else "UNKNOWN"
    base=heading.end() if heading else 0
    para_start=base
    for m in re.finditer(r"\n[ \t]*\n+",text[base:start]):para_start=base+m.end()
    context=text[para_start:end]
    prefix=text[base:para_start]
    if REPORTED.search(context):return "QUOTED_AUTHORITY","reported_other_court"
    if PARTY.search(context) or PARTY_REPORT.search(context) or PARTY_SUBJECT.search(text[para_start:start]) or re.search(r"\b(?:counsel|the\s+(?:petitioner|respondent|appellant|defendant))\s+(?:has\s+)?(?:relied|relies|followed|follows|approved|distinguished|doubted|overruled|disapproved)\b",context,re.I):return "PARTY","explicit_party"
    if section=="ARGUMENTS":return "PARTY","arguments_heading"
    if INTRO_QUOTE.search(prefix):return "QUOTED_AUTHORITY","reported_quote_intro"
    if (PARTY.search(prefix) or PARTY_REPORT.search(prefix)) and not re.match(r"\s*(?:\d+\.\s*)?having\s+(?:heard|considered)\s+(?:the\s+)?(?:parties|submissions|arguments|counsel)\b",context,re.I):return "PARTY","inherited_party_scope"
    if COURT_VOICE.search(context) or re.search(r"\b(?:we|this\s+court|i)\s+(?:do(?:es)?\s+not|did\s+not|cannot|may|might|shall|should|would|could|will\s+not)\s+(?:follow|rely|approve|distinguish|doubt|overrule|disapprove)\b",context,re.I):return "COURT","explicit_current_court_voice"
    return "UNKNOWN","insufficient_actor_evidence"

def analyze(text,document_id="fixture",surface_id="page"):
    spans=detect(text,document_id,surface_id);groups=group_mentions(text,spans)
    sentences={r["sentence_index"]:r for r in sentence_spans(text)}
    depth=quote_depth(text);out=[]
    for g in groups:
        a,b=g["start_char"],g["end_char"];s=sentences.get(g["sentence_index"])
        row={"event_id":"TRT_"+sha(g["group_id"]+"\0"+VERSION)[:24],"group_id":g["group_id"],
             "target_start":a,"target_end":b,"target_text":text[a:b],"case_name":g["case_name"],
             "reporters":g["reporters"],"target_case_id":None,"actor":"UNKNOWN","treatment":"REFERRED_TO",
             "predicate":None,"predicate_start":None,"predicate_end":None,"polarity":"NONE",
             "status":"ABSTAIN","reason":"no_target_local_predicate","is_judicial_treatment":False,
             "eligible_for_temporal_update":False,"version":VERSION}
        if s is None:out.append(row);continue
        ca,cb=clause_bounds(text,a,b);ca=max(ca,s["start_char"]);cb=min(cb,s["end_char"])
        row["context_start"]=ca;row["context_end"]=cb;row["context_text"]=text[ca:cb]
        actor,actor_reason=actor_for(text,a,b,depth)
        row.update(actor=actor,actor_reason=actor_reason)
        peers=[p for p in groups if p["group_id"]!=g["group_id"] and ca<=p["start_char"]<cb]
        triggers=[]
        for m in TRIGGER.finditer(text,ca,cb):
            x,y=m.span()
            if x<b and y>a:continue
            # Only direct objects of active predicates or direct passive subjects.
            pre=y<=a and re.fullmatch(r"\s*(?:(?:the\s+)?(?:decision|judg(?:e)?ment|ruling|principle)\s+(?:in|of)\s+)?[\"“‘(]*\s*",text[y:a],re.I)
            post=x>=b and re.fullmatch(r"[)\] ,\t]*(?:(?:has|have|had)\s+been\s+|(?:is|was|were|are|be|been)\s+)(?:(?:expressly|specifically)\s+)?",text[b:x],re.I)
            if pre or post:triggers.append((m,0 if pre else 1))
        if len(triggers)!=1:
            if peers:row["reason"]="multiple_targets_or_predicates"
            out.append(row);continue
        m,direction=triggers[0];x,y=m.span()
        row.update(predicate=m.group(),predicate_start=x,predicate_end=y)
        actor,actor_reason=actor_for(text,min(a,x),max(b,y),depth)
        row.update(actor=actor,actor_reason=actor_reason)
        context=text[ca:cb]
        if NEGATION.search(context):row.update(polarity="NEGATED",reason="negation_or_refusal")
        elif CONDITIONAL.search(context):row.update(polarity="CONDITIONAL",reason="conditional_or_modal")
        elif peers:row.update(polarity="UNCERTAIN",reason="multiple_targets_in_clause")
        elif any(depth[i]!=depth[x] for i in range(min(a,x),max(b,y)) if text[i] not in '“”‘’"\''):row.update(polarity="UNCERTAIN",reason="quote_boundary_between_predicate_and_target")
        elif actor=="UNKNOWN":row.update(polarity="UNCERTAIN",reason="actor_not_established")
        elif actor=="COURT" and (direction!=0 or not CURRENT_SUBJECT.search(text[ca:x])):
            row.update(polarity="UNCERTAIN",reason="current_court_not_direct_predicate_subject")
        elif actor=="PARTY" and direction==0 and not PARTY_SUBJECT.search(text[ca:x]):
            row.update(polarity="UNCERTAIN",reason="party_not_direct_predicate_subject")
        else:
            # Direct action language, not e.g. evidence "relied upon" or a reported
            # historical passive without a subject establishing the current court.
            row.update(polarity="AFFIRMED",treatment=m.lastgroup,status="TREATMENT_CANDIDATE",reason="direct_target_local_predicate")
            row["is_judicial_treatment"]=actor=="COURT"
        out.append(row)
    return out
