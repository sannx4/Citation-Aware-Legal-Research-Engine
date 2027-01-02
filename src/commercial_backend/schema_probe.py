"""Shared constraint probe runs on SQLite or actual PostgreSQL.

Only synthetic rows are inserted, inside a transaction rolled back at exit.
No actual corpus, migrations or rights approvals are created.
"""
from datetime import date
from uuid import uuid4
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from . import models as m

def verify_constraints(c):
    tenant="SYNTHETIC_SCHEMA_"+uuid4().hex
    scopes=[{"tenant_id":tenant,"dataset_id":"SYN_A"},
            {"tenant_id":tenant,"dataset_id":"SYN_B"},
            {"tenant_id":tenant+"2","dataset_id":"SYN_A"}]
    a,b,other=scopes
    done=[]
    def put(model,scope=None,**values):
        c.execute(insert(model.__table__).values(**(scope or {}),**values))
    def reject(label,model,scope=None,**v):
        try:
            with c.begin_nested():put(model,scope,**v)
        except IntegrityError:
            done.append(label);return
        raise AssertionError("constraint_not_enforced:"+label)
    for t in (tenant,tenant+"2"):
        put(m.Tenant,tenant_id=t,label="Synthetic constraint probe")
    for scope in scopes:
        put(m.Dataset,scope,kind="SYNTHETIC")
    put(m.Source,a,source_id="S1")
    reject("cross_dataset_source_fk",m.Document,b,document_id="D1",source_id="S1",document_type="JUDGMENT")
    reject("cross_tenant_source_fk",m.Document,other,document_id="D1",source_id="S1",document_type="JUDGMENT")
    reject("unattested_scope",m.Source,a,source_id="S2",access_scope="COMMERCIAL")
    reject("publication_blocked",m.Source,a,source_id="S3",publication_allowed=True)
    put(m.Document,a,document_id="D1",source_id="S1",document_type="JUDGMENT",filing_year=2017)
    put(m.Document,a,document_id="DS",source_id="S1",document_type="STATUTE")
    put(m.DocumentVersion,a,document_id="D1",version_id="V1",pdf_sha256="a"*64)
    put(m.DocumentVersion,a,document_id="DS",version_id="VS",pdf_sha256="b"*64)
    df=c.execute(select(m.DocumentVersion.__table__.c.decision_lower).where(
       m.DocumentVersion.__table__.c.tenant_id==tenant,m.DocumentVersion.__table__.c.document_id=="D1")).scalar_one()
    if df is not None:raise AssertionError("unknown_date_was_imputed")
    done.append("unknown_decision_date_stays_null")
    reject("duplicate_pdf_version",m.DocumentVersion,a,document_id="D1",version_id="V2",pdf_sha256="a"*64)
    reject("invalid_date_precision",m.DocumentVersion,a,document_id="D1",version_id="V3",pdf_sha256="c"*64,decision_precision="UNKNOWN",decision_lower=date(2026,1,1))
    reject("invalid_exact_date",m.DocumentVersion,a,document_id="D1",version_id="V4",pdf_sha256="d"*64,decision_precision="EXACT",decision_lower=date(2026,1,1),decision_upper=date(2026,1,2))
    reject("invalid_chunk_range",m.Chunk,a,document_id="D1",version_id="V1",chunk_id="BAD",chunk_text="x",text_sha256="c"*64,start_char=2,end_char=1)
    put(m.Chunk,a,document_id="D1",version_id="V1",chunk_id="C1",chunk_text="synthetic",text_sha256="a"*64)
    reject("bad_page_range",m.PageSpan,a,document_id="D1",version_id="V1",span_id="P0",page_index=-1,page_text_sha256="a"*64,start_char=0,end_char=1)
    put(m.PageSpan,a,document_id="D1",version_id="V1",span_id="P1",page_index=0,page_text_sha256="a"*64,start_char=0,end_char=1)
    put(m.ChunkPageSpan,a,document_id="D1",version_id="V1",chunk_id="C1",span_id="P1",ordinal=0)
    reject("wrong_version_span",m.ChunkPageSpan,a,document_id="D1",version_id="V1",chunk_id="C1",span_id="P2",ordinal=1)
    put(m.Authority,b,case_id="CASE_B",canonical_name="Synthetic authority")
    reject("cross_dataset_authority",m.Citation,a,document_id="D1",version_id="V1",mention_id="M0",citation_text="candidate",target_case_id="CASE_B")
    put(m.Citation,a,document_id="D1",version_id="V1",mention_id="M1",citation_text="candidate",chunk_id="C1")
    reject("no_automatic_legal_effect",m.TreatmentEvent,a,event_id="E0",document_id="D1",version_id="V1",mention_id="M1",actor="PARTY",treatment="OVERRULED",legal_effect="OVERRULED")
    put(m.TreatmentEvent,a,event_id="E1",document_id="D1",version_id="V1",mention_id="M1",actor="PARTY",treatment="OVERRULED")
    for sid in ("SYN_OLD","SYN_NEW"):
        put(m.Statute,a,statute_id=sid,title=sid)
        put(m.StatuteEdition,a,statute_id=sid,document_id="DS",version_id="VS")
        put(m.Provision,a,statute_id=sid,provision_key=sid+":SECTION:1",number="1",provision_type="SECTION")
        put(m.ProvisionVersion,a,statute_id=sid,provision_key=sid+":SECTION:1",version_id="H1",
            source_document_id="DS",source_version_id="VS",body_sha256="e"*64)
    reject("wrong_parent_statute",m.Provision,a,statute_id="SYN_NEW",provision_key="child",parent_key="SYN_OLD:SECTION:1",number="a",provision_type="CLAUSE")
    reject("invalid_version_interval",m.ProvisionVersion,a,statute_id="SYN_OLD",provision_key="SYN_OLD:SECTION:1",version_id="H2",
           source_document_id="DS",source_version_id="VS",body_sha256="e"*64,effective_precision="EXACT",effective_from=date(2026,2,1),effective_to=date(2026,1,1))
    reject("wrong_statute_edition",m.ProvisionVersion,a,statute_id="SYN_OLD",provision_key="SYN_OLD:SECTION:1",version_id="H3",
           source_document_id="D1",source_version_id="V1",body_sha256="e"*64)
    reject("missing_review_evidence",m.Mapping,a,mapping_id="X0",old_statute_id="SYN_OLD",new_statute_id="SYN_NEW",relation="EXACT",review_state="REVIEWER_ATTESTED")
    put(m.Mapping,a,mapping_id="X1",old_statute_id="SYN_OLD",new_statute_id="SYN_NEW",relation="UNCERTAIN")
    reject("mapping_wrong_side",m.MappingMember,a,mapping_id="X1",side="OLD",statute_id="SYN_NEW",
           provision_key="SYN_NEW:SECTION:1",version_id="H1",old_statute_id="SYN_OLD",new_statute_id="SYN_NEW")
    put(m.MappingMember,a,mapping_id="X1",side="NEW",statute_id="SYN_NEW",provision_key="SYN_NEW:SECTION:1",version_id="H1",old_statute_id="SYN_OLD",new_statute_id="SYN_NEW")
    return {"passed_checks":done,"checks":len(done),"synthetic":True}
