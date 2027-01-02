"""Completely fictional, isolated development fixtures. No real legal mappings."""
from pathlib import Path
from tempfile import TemporaryDirectory

import fitz

from src.ingestion.commercial_intake import sha_file
from src.processing.commercial_evidence import digest
from src.statutes.commercial_statute_history import Store
from src.statutes.commercial_provision_resolution import Hierarchy, traverse
from src.statutes.commercial_statute_comparison import compare, transition_query, crosswalk_candidates, mapping_report

REVIEW={"reviewer":"Synthetic developer", "review_ref":"fictional fixture; not legal evidence", "reviewed_on":"2006-01-01"}

class Fixture:
    def __init__(self,root):
        self.root=Path(root)
        self.store=Store(self.root,synthetic=True)
        self.docs={}

    def source(self,s,name,lines,source_kind="ENACTED_EDITION"):
        path=self.root/"data/raw/statutes"/(name+".pdf")
        path.parent.mkdir(parents=True,exist_ok=True)
        with fitz.open() as pdf:
            page=pdf.new_page()
            page.insert_text((36,36),"\n".join(["SYNTHETIC FIXTURE - NOT LAW"]+lines),fontsize=10)
            pdf.save(path)
        with fitz.open(path) as pdf:
            native=pdf[0].get_text("text")
        h=sha_file(path)
        self.docs[name]=(h,native,None)
        req={**REVIEW,"synthetic":True,"source_kind":source_kind,"edition_label":"synthetic "+name,
             "official_source_ref":"synthetic source fixture", "rights_evidence_ref":"original fictional sample",
             "edition_review_ref":"synthetic fixture review", "edition_confirmed":True,"complete_edition":True,
             "statute_ids":[s],"source_url":"https://example.invalid/"+name,"observed_on":"2005-12-01",
             "file_name":path.name,"pdf_sha256":h,"edition_span":self.span(name,"SYNTHETIC FIXTURE - NOT LAW")}
        source=self.store.add("SOURCE",[req])[0]
        self.docs[name]=(h,native,source["record_id"])
        return source

    def span(self,name,text):
        h,native,rid=self.docs[name]
        a=native.index(text)
        return {"source_id":rid,"pdf_sha256":h,"page_index":0,"page_text_sha256":digest(native),
                "start_char":a,"end_char":a+len(text),"text":text}

    def event(self,s,target,action,name,action_text,when,before=(),after=(),precision="EXACT",**kw):
        req={**REVIEW,"statute_id":s,"target_key":target,"action":action,
             "observed_change":"fictional change", "action_evidence":self.span(name,action_text),
             "date_precision":precision,"date_value":when,"before_spans":list(before),"after_spans":list(after),
             **kw}
        if precision=="UNKNOWN":
            req["unknown_date_reason"]="fictional uncertain date"
        else:
            req["date_evidence"]=self.span(name,when)
        return self.store.add("EVENT",[req])[0]

    def version(self,k,body,start,end=None,*,end_kind=None,coverage="2005-12-31",**kw):
        req={**REVIEW,"provision_key":k,"body_spans":[body],"start_event_id":start["record_id"],
             "end_kind":end_kind or ("EVENT" if end else "OPEN_REVIEWED"),
             "end_event_id":end["record_id"] if end else None,"end_reason":"fixture horizon only",
             "coverage_through":coverage,"coverage_evidence":body,"coverage_review_ref":"fictional coverage review",**kw}
        return self.store.add("VERSION",[req])[0]

    def pair(self,left="IPC_1860",right="BNS_2023",suffix="A"):
        l,r=left+":SECTION:8",right+":SECTION:9"
        a,b,c="old"+suffix,"changed"+suffix,"new"+suffix
        old="8. Fictional blue ledger registration."
        changed="8. Fictional blue ledger registration with extra receipt."
        new="9. Fictional blue ledger registration with optional receipt."
        self.source(left,a,["Commencement on 2000-01-01",old])
        self.source(left,b,["Substitution on 2001-01-01",changed,"Repeal on 2003-01-01"])
        self.source(right,c,["Commencement on 2003-01-01",new,"Fictional saving for pending blue ledger matters."])
        x,y,z=self.span(a,old),self.span(b,changed),self.span(c,new)
        start=self.event(left,l,"COMMENCEMENT",a,"Commencement on 2000-01-01","2000-01-01")
        sub=self.event(left,l,"SUBSTITUTION",b,"Substitution on 2001-01-01","2001-01-01",[x],[y])
        repeal=self.event(left,None,"REPEAL",b,"Repeal on 2003-01-01","2003-01-01")
        commence=self.event(right,None,"COMMENCEMENT",c,"Commencement on 2003-01-01","2003-01-01")
        v1=self.version(l,x,start,sub)
        v2=self.version(l,y,sub,repeal)
        v3=self.version(r,z,commence)
        mapping_req={**REVIEW,"old_statute_id":left,"new_statute_id":right,"old_version_ids":[v2["record_id"]],
                     "new_version_ids":[v3["record_id"]],"relation":"PARTIAL",
                     "difference_summary":"Fictional receipt wording differs.","scope_notes":"Synthetic sample only",
                     "old_evidence":[y],"new_evidence":[z]}
        m=self.store.add("CROSSWALK",[mapping_req])[0]
        g=self.store.add("GOLD",[{"reviewer":"Synthetic second reviewer","review_ref":"fictional grading",
            "reviewed_on":"2006-01-02","mapping_id":m["record_id"],"verdict":"CONFIRMED",
            "independent_reference":"fictional independent answer","review_notes":"synthetic mapping"}])[0]
        tr=self.store.add("TRANSITION",[{**REVIEW,"old_statute_id":left,"new_statute_id":right,
            "repeal_event_id":repeal["record_id"],"commencement_event_id":commence["record_id"],
            "savings_spans":[self.span(c,"Fictional saving for pending blue ledger matters.")],
            "required_fact_dates":["event_date","proceeding_start_date"],"reviewed_scope":"fictional",
            "observed_savings":"Review only; no legal applicability."}])[0]
        return {"left_key":l,"right_key":r,"v1":v1,"v2":v2,"v3":v3,"start":start,"sub":sub,
                "repeal":repeal,"commence":commence,"mapping":m,"gold":g,"transition":tr,
                "mapping_req":mapping_req,"old_span":x,"changed_span":y,"new_span":z}

def hierarchy_fixture(old_hash='a'*64,new_hash='b'*64):
    def row(s,pid,kind,n,text,parent=None):
        return {"statute_id":s,"provision_id":pid,"provision_type":kind,"number":n,
                "text":text,"title":"Fictional blue ledger","parent_provision_id":parent,"needs_review":False}
    s="IPC_1860";t="BNS_2023"
    rows=[row(s,"p8","SECTION","8","Fictional registration. Section 9 of this Act."),
          row(s,"p8_2","SUBSECTION","2","Fictional second part.","p8"),
          row(s,"p8_2a","CLAUSE","a","Fictional clause.","p8_2"),
          row(s,"p8_exp","EXPLANATION","1","Fictional explanation.","p8"),
          row(s,"p8_prov","PROVISO","1","Fictional proviso.","p8"),
          row(s,"p9","SECTION","9","Section 8 of this Act."),
          row(t,"n9","SECTION","9","Fictional ledger registration. Section 8 of IPC.")]
    editions=[{"statute_id":s,"pdf_sha256":old_hash,"edition_state":"SYNTHETIC_FIXTURE"},
              {"statute_id":t,"pdf_sha256":new_hash,"edition_state":"SYNTHETIC_FIXTURE"}]
    return Hierarchy(rows,editions)

def demo():
    with TemporaryDirectory() as temp:
        f=Fixture(temp);p=f.pair()
        store=f.store
        h=hierarchy_fixture(f.docs["changedA"][0],f.docs["newA"][0])
        nested=h.link("Section 8(2)(a) of IPC; Explanation I to Section 8 of IPC; Section 8(7) of IPC","SYNTH","C")
        graph=list(h.graph())
        start=h.identity(h.eligible["p8"])["candidate_version_id"]
        g=traverse(graph,start)
        candidates=[x for x in crosswalk_candidates(h,("IPC_1860","BNS_2023"))]
        qa=mapping_report(store,candidates)
        cmp=compare(store,p["left_key"],p["right_key"],"2002-01-01","2004-01-01","2006-01-03")
        transition=transition_query(store,"IPC_1860","BNS_2023",{"event_date":"2002-01-01"},"2006-01-03")
        return {"dataset":"SYNTHETIC_DEVELOPMENT_FIXTURES_NOT_REAL_LAW",
                "nested_link_statuses":[r["status"] for r in nested],
                "graph_edges":len(graph),"cycle_safe_visited":len(g["visited"]),
                "amendment_events":len(store.list("EVENT")),"immutable_versions":len(store.list("VERSION")),
                "interval_qa":store.interval_qa(),"crosswalk_gold_sample":qa,
                "comparison_status":cmp["status"],"text_difference_present":bool(cmp["textual_differences"]["unified_diff"]),
                "transition_missing_facts":transition["records"][0]["missing_fact_dates"],
                "real_reviewed_sources_added":0,"legal_applicability":"NOT_DETERMINED","publication_allowed":False}
