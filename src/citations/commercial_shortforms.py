"""Resolve short forms to explicit antecedent spans, never infer verified case identity."""
from __future__ import annotations
import re
from src.citations.commercial_span_detector import sha

RX=re.compile(r"\b(?:supra|ibid\.?|aforesaid\s+(?:decision|judgment|judgement|case))\b\.?",re.I)
PARA=re.compile(r"\n[ \t]*\n+|\n(?=[ \t]*\d+[.)][ \t]+)")
QUOTE=re.compile(r'["“”]')

def resolve_shortforms(text,groups,document_id="fixture"):
    # Treat paragraphs as closed scopes. Quotation transitions also create closed
    # scopes, including after a closed quote. Never resolve inside a quote.
    starts=[0]+[m.end() for m in PARA.finditer(text)]
    ends=[m.start() for m in PARA.finditer(text)]+[len(text)]
    quote_state=False;transitions=[(0,False)]
    for q in QUOTE.finditer(text):
        if q.group()=="“":quote_state=True
        elif q.group()=="”":quote_state=False
        else:quote_state=not quote_state
        transitions.append((q.end(),quote_state))
    def segment(pos):
        return max((k for k in transitions if k[0]<=pos),key=lambda x:x[0])
    out=[];text_sha=sha(text)
    for m in RX.finditer(text):
        # 'supra' immediately following a name is still only a short reference.
        a,b=m.span()
        # A terminal period on a plain word is sentence punctuation, but Ibid. is conventionally included.
        if m.group().endswith(".") and not m.group().lower().startswith("ibid"):b-=1
        p=next(((s,e) for s,e in zip(starts,ends) if s<=a<e),(a,a))
        qs,inside=segment(a)
        eligible=[g for g in groups if max(p[0],qs)<=g["start_char"]<g["end_char"]<=a
                  and g["end_char"]<=p[1] and segment(g["start_char"])==segment(max(g["start_char"],g["end_char"]-1))==(qs,False)]
        # Multiple appearances remain ambiguous unless they have the exact same
        # normalized structured reporter set AND name; do not equate on name alone.
        unique={g["group_id"]:g for g in eligible}
        target=next(iter(unique.values())) if len(unique)==1 and not inside else None
        reason="unique_explicit_antecedent" if target else "quoted_scope" if inside else "ambiguous_antecedents" if len(unique)>1 else "no_antecedent_in_scope"
        out.append({"reference_id":"SHORT_"+sha(f"{document_id}:{a}:{b}:{text_sha}")[:24],
                    "start_char":a,"end_char":b,"text":text[a:b],"status":"ANTECEDENT_CANDIDATE" if target else "ABSTAIN",
                    "antecedent_group_id":target["group_id"] if target else None,
                    "target_case_id":None,"candidate_group_ids":list(unique),"reason":reason})
    return out
