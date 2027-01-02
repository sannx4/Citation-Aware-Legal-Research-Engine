"""Authored synthetic scenario. No PDF, approval, release DB or ledger created."""
from __future__ import annotations
import json
from src.citations.commercial_temporal_evidence import evidence,normalize_review,digest,parse_dates
from src.citations.commercial_temporal_ledger import snapshot
from src.citations.commercial_temporal_ops import FIXTURE,publish
from src.ingestion.commercial_release import hash_value
class FixtureContext:
    scope="synthetic_fixture_only";rid="SYNTHETIC_NO_REAL_RELEASE";created_at="2024-02-01T00:00:00+00:00"
    def __init__(self,docs):self.docs=docs
    def select(self,did,text):
        native=self.docs[did];a=native.index(text)
        return evidence(did,digest("SYNTHETIC:"+native),0,native,a,a+len(text))
    def verify(self,ev):
        native=self.docs[ev["document_id"]];expected=evidence(ev["document_id"],digest("SYNTHETIC:"+native),0,native,ev["start_char"],ev["end_char"])
        if expected!=ev:raise ValueError("fixture_evidence_mismatch")
        return expected
    def availability(self,did):return self.created_at
def nested_span(text,substring):
    a=text.index(substring);return {"start_char":a,"end_char":a+len(substring),"text":substring}
def fixture(root):
    data=json.loads((root/FIXTURE).read_text(encoding="utf-8"));ctx=FixtureContext(data["documents"]);rows=[]
    def review(k,did,span,**kw):
        return dict(kind=k,reviewer="SYNTHETIC_FIXTURE_NOT_REAL_REVIEW",evidence_ref="SYNTHETIC_FIXTURE_ONLY",evidence=ctx.select(did,span),**kw)
    for did,text in data["documents"].items():
        for item in parse_dates(text):
            rows.append(review("DATE",did,item["text"],date_kind=item["date_kind"],precision=item["precision"],date_value=item["date_value"]))
    for x in data["claims"]:
        q=dict(x);k=q.pop("kind");did=q.pop("source");span=q.pop("context");target=q.pop("target");target_span=q.pop("target_identity")
        if k=="TREATMENT":
            q["citation_span"]=nested_span(span,q.pop("citation"));q["predicate_span"]=nested_span(span,q.pop("predicate"))
            quote=q.pop("proposition",None)
            if quote:q["proposition_evidence"]=ctx.select(target,quote)
        rows.append(review(k,did,span,target_evidence=ctx.select(target,target_span),identity_review_ref="SYNTHETIC_NO_REAL_IDENTITY",**q))
    env=[];seen=set()
    for r in rows:
        p=normalize_review(r,ctx);h=hash_value(p)
        if h not in seen:
            env.append({"record_id":h,"recorded_at":"2024-02-02T00:00:00+00:00","payload":p});seen.add(h)
    return ctx,rows,env
def demo(root):
    ctx,rows,env=fixture(root)
    result={}
    for cutoff,knowledge in [("2018-12-31","2024-03-01"),("2020-06-30","2024-03-01"),("2025-01-01","2025-01-01"),("2018-12-31","2018-12-31")]:
        r=snapshot(env,cutoff,knowledge,ctx.rid,ctx.created_at)
        result[f"{cutoff}|{knowledge}"]=r
    output=publish(root,"synthetic_demo",{"dataset":"AUTHORED_SYNTHETIC_FIXTURE","snapshots":result})
    return {"dataset":"AUTHORED_SYNTHETIC_FIXTURE","documents":len(ctx.docs),"review_observations":len(env),
            "snapshots":{k:{"status":v["status"],"included_observations":len(v["observations"]),"counts":v["counts"],
                           "legal_state_updates":v["legal_state_updates"]} for k,v in result.items()},
            "real_documents_verified":0,"output":output}
