"""Day 063 relational projection foundation (SQLAlchemy 2).

Composite keys bind every reference to tenant + dataset; no RLS/authentication
claim. Documents, legal identities and observed candidate events are distinct.
Original JSONL/SQLite/PDF remain authoritative evidence; this creates no data.
"""
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKeyConstraint,
                        Index, Integer, MetaData, String, Text, UniqueConstraint, false)
from sqlalchemy.orm import DeclarativeBase

SCHEMA_VERSION="060_063_v1"

class Base(DeclarativeBase):
    metadata=MetaData(naming_convention={"ix":"ix_%(table_name)s_%(column_0_name)s",
        "pk":"pk_%(table_name)s","uq":"uq_%(table_name)s_%(column_0_name)s",
        "ck":"ck_%(table_name)s_%(constraint_name)s","fk":"fk_%(table_name)s_%(column_0_name)s"})

def ident(pk=False,nullable=False):
    return Column(String(320),primary_key=pk,nullable=nullable)
def hashcol(nullable=False):
    return Column(String(64),nullable=nullable)
def enumcheck(column,values,name):
    return CheckConstraint(column+" IN ("+", ".join("'"+x+"'" for x in values)+")",name=name)
def sha_check(column,name):
    # Format (hex alphabet) also validated in future ingestion. Length enforced here.
    return CheckConstraint(column+" IS NULL OR length("+column+") = 64",name=name)
def scoped_fk(local,target,remote,name):
    return ForeignKeyConstraint(["tenant_id","dataset_id",*local],
        [target+".tenant_id",target+".dataset_id",*[target+"."+k for k in remote]],name=name)
def fk_dataset():
    return scoped_fk([],"lre_dataset",[],"fk_dataset")
def review_check():
    return enumcheck("review_state",["UNREVIEWED","NEEDS_REVIEW","REVIEWER_ATTESTED","REJECTED"],"review_state")
def review_ref_check():
    return CheckConstraint("review_state <> 'REVIEWER_ATTESTED' OR (review_ref IS NOT NULL AND length(trim(review_ref)) > 0)",name="review_evidence")
def source_ranges(prefix):
    return CheckConstraint(
        f"({prefix}_precision = 'UNKNOWN' AND {prefix}_lower IS NULL AND {prefix}_upper IS NULL) OR "
        f"({prefix}_precision = 'EXACT' AND {prefix}_lower IS NOT NULL AND {prefix}_upper IS NOT NULL AND {prefix}_lower = {prefix}_upper) OR "
        f"({prefix}_precision = 'YEAR' AND {prefix}_lower IS NOT NULL AND {prefix}_upper IS NOT NULL AND {prefix}_lower < {prefix}_upper)",
        name=prefix+"_range")
def offsets_optional():
    return CheckConstraint("(start_char IS NULL AND end_char IS NULL) OR (start_char IS NOT NULL AND end_char IS NOT NULL AND start_char >= 0 AND end_char > start_char)",name="offset_range")
def blocked():
    return CheckConstraint("publication_allowed = false",name="no_publication")

class Scoped:
    tenant_id=ident(True)
    dataset_id=ident(True)

class Review:
    review_state=Column(String(32),nullable=False,default="UNREVIEWED",server_default="UNREVIEWED")
    review_ref=Column(Text,nullable=True)
    publication_allowed=Column(Boolean,nullable=False,server_default=false(),default=False)

class Tenant(Base):
    __tablename__="lre_tenant"
    tenant_id=ident(True)
    label=Column(String(200),nullable=False)
    __table_args__=(CheckConstraint("length(trim(tenant_id)) > 0",name="tenant_nonempty"),)

class Dataset(Base,Scoped):
    __tablename__="lre_dataset"
    kind=Column(String(32),nullable=False)
    approval_ref=Column(Text,nullable=True)
    release_id=ident(nullable=True)
    publication_allowed=Column(Boolean,nullable=False,server_default=false(),default=False)
    __table_args__=(ForeignKeyConstraint(["tenant_id"],["lre_tenant.tenant_id"],name="fk_dataset_tenant"),
        enumcheck("kind",["SYNTHETIC","LOCAL_UNVERIFIED","APPROVED_RESEARCH","APPROVED_COMMERCIAL"],"dataset_kind"),
        CheckConstraint("kind NOT IN ('APPROVED_RESEARCH','APPROVED_COMMERCIAL') OR (approval_ref IS NOT NULL AND length(trim(approval_ref)) > 0 AND release_id IS NOT NULL)",name="approval_ref"),
        CheckConstraint("length(trim(dataset_id)) > 0",name="dataset_nonempty"),blocked())

class Source(Base,Scoped,Review):
    __tablename__="lre_source"
    source_id=ident(True)
    access_scope=Column(String(20),nullable=False,server_default="UNVERIFIED")
    locator=Column(Text,nullable=True)
    policy_ref=Column(Text,nullable=True)
    __table_args__=(fk_dataset(),review_check(),review_ref_check(),blocked(),
        enumcheck("access_scope",["UNVERIFIED","RESEARCH","COMMERCIAL","REVOKED"],"access_scope"),
        CheckConstraint("access_scope IN ('UNVERIFIED','REVOKED') OR (policy_ref IS NOT NULL AND length(trim(policy_ref)) > 0)",name="scope_evidence"))

class Document(Base,Scoped,Review):
    __tablename__="lre_document"
    document_id=ident(True)
    source_id=ident()
    document_type=Column(String(20),nullable=False)
    title=Column(Text,nullable=True)
    filing_year=Column(Integer,nullable=True)
    __table_args__=(scoped_fk(["source_id"],"lre_source",["source_id"],"fk_document_source"),
        enumcheck("document_type",["JUDGMENT","STATUTE","OTHER"],"document_type"),
        CheckConstraint("filing_year IS NULL OR filing_year BETWEEN 1 AND 9999",name="filing_year"),
        review_check(),review_ref_check(),blocked())

class DocumentVersion(Base,Scoped,Review):
    __tablename__="lre_document_version"
    document_id=ident(True)
    version_id=ident(True)  # Stable upstream release-bound version or immutable local candidate key.
    pdf_sha256=hashcol()
    source_observed_at=Column(DateTime(timezone=True),nullable=True)
    knowledge_recorded_at=Column(DateTime(timezone=True),nullable=True)
    decision_precision=Column(String(10),nullable=False,server_default="UNKNOWN")
    decision_lower=Column(Date,nullable=True)
    decision_upper=Column(Date,nullable=True)  # Inclusive uncertainty bound, not filing year.
    page_count=Column(Integer,nullable=True)
    __table_args__=(scoped_fk(["document_id"],"lre_document",["document_id"],"fk_version_document"),
        UniqueConstraint("tenant_id","dataset_id","document_id","pdf_sha256",name="uq_document_bytes"),
        sha_check("pdf_sha256","pdf_hash"),source_ranges("decision"),
        CheckConstraint("page_count IS NULL OR page_count > 0",name="page_count"),
        review_check(),review_ref_check(),blocked())

class Chunk(Base,Scoped,Review):
    __tablename__="lre_chunk"
    document_id=ident(True)
    version_id=ident(True)
    chunk_id=ident(True)
    text_sha256=hashcol()
    chunk_text=Column(Text,nullable=False)
    start_char=Column(Integer,nullable=True)
    end_char=Column(Integer,nullable=True)
    __table_args__=(scoped_fk(["document_id","version_id"],"lre_document_version",
                             ["document_id","version_id"],"fk_chunk_version"),
        offsets_optional(),sha_check("text_sha256","text_hash"),review_check(),review_ref_check(),blocked())

class PageSpan(Base,Scoped,Review):
    __tablename__="lre_page_span"
    document_id=ident(True)
    version_id=ident(True)
    span_id=ident(True)
    page_index=Column(Integer,nullable=False)  # 0-based, native page offsets.
    page_text_sha256=hashcol()
    start_char=Column(Integer,nullable=False)
    end_char=Column(Integer,nullable=False)
    __table_args__=(scoped_fk(["document_id","version_id"],"lre_document_version",
                             ["document_id","version_id"],"fk_span_version"),
        UniqueConstraint("tenant_id","dataset_id","document_id","version_id","page_index","page_text_sha256","start_char","end_char",name="uq_native_page_span"),
        CheckConstraint("page_index >= 0 AND start_char >= 0 AND end_char > start_char",name="valid_page_span"),
        sha_check("page_text_sha256","page_text_hash"),review_check(),review_ref_check(),blocked())

class ChunkPageSpan(Base,Scoped):
    __tablename__="lre_chunk_page_span"
    document_id=ident(True)
    version_id=ident(True)
    chunk_id=ident(True)
    span_id=ident(True)
    ordinal=Column(Integer,nullable=False)
    __table_args__=(scoped_fk(["document_id","version_id","chunk_id"],"lre_chunk",
                             ["document_id","version_id","chunk_id"],"fk_chunk_span_chunk"),
        scoped_fk(["document_id","version_id","span_id"],"lre_page_span",
                  ["document_id","version_id","span_id"],"fk_chunk_span_span"),
        UniqueConstraint("tenant_id","dataset_id","document_id","version_id","chunk_id","ordinal",name="uq_chunk_span_order"),
        CheckConstraint("ordinal >= 0",name="span_ordinal"))

class Authority(Base,Scoped,Review):
    __tablename__="lre_authority"
    case_id=ident(True)
    canonical_name=Column(Text,nullable=True)
    __table_args__=(fk_dataset(),review_check(),review_ref_check(),blocked())

class Citation(Base,Scoped,Review):
    __tablename__="lre_citation"
    document_id=ident(True)
    version_id=ident(True)
    mention_id=ident(True)
    chunk_id=ident(nullable=True)
    target_case_id=ident(nullable=True)
    citation_text=Column(Text,nullable=False)
    start_char=Column(Integer,nullable=True)  # Chunk-relative if known.
    end_char=Column(Integer,nullable=True)
    __table_args__=(scoped_fk(["document_id","version_id"],"lre_document_version",
                             ["document_id","version_id"],"fk_citation_version"),
        scoped_fk(["document_id","version_id","chunk_id"],"lre_chunk",
                  ["document_id","version_id","chunk_id"],"fk_citation_chunk"),
        scoped_fk(["target_case_id"],"lre_authority",["case_id"],"fk_citation_authority"),
        offsets_optional(),CheckConstraint("chunk_id IS NOT NULL OR start_char IS NULL",name="offset_requires_chunk"),
        review_check(),review_ref_check(),blocked(),
        Index("ix_citation_target","tenant_id","dataset_id","target_case_id"))

class TreatmentEvent(Base,Scoped,Review):
    __tablename__="lre_treatment_event"
    event_id=ident(True)
    document_id=ident()
    version_id=ident()
    mention_id=ident()
    actor=Column(String(32),nullable=False,server_default="UNKNOWN")
    treatment=Column(String(32),nullable=False)
    proposition_ref=Column(Text,nullable=True)
    source_precision=Column(String(10),nullable=False,server_default="UNKNOWN")
    source_lower=Column(Date,nullable=True);source_upper=Column(Date,nullable=True)
    knowledge_recorded_at=Column(DateTime(timezone=True),nullable=True)
    legal_effect=Column(String(32),nullable=False,server_default="NOT_ADJUDICATED")
    __table_args__=(scoped_fk(["document_id","version_id","mention_id"],"lre_citation",
                             ["document_id","version_id","mention_id"],"fk_treatment_citation"),
        enumcheck("actor",["COURT","PARTY","QUOTED_AUTHORITY","UNKNOWN"],"actor"),
        enumcheck("treatment",["FOLLOWED","RELIED_ON","APPROVED","DISTINGUISHED","DOUBTED","OVERRULED","DISAPPROVED","REFERRED_TO","UNKNOWN"],"treatment"),
        source_ranges("source"),CheckConstraint("legal_effect = 'NOT_ADJUDICATED'",name="no_legal_effect"),
        review_check(),review_ref_check(),blocked())

class Statute(Base,Scoped,Review):
    __tablename__="lre_statute"
    statute_id=ident(True)
    title=Column(Text,nullable=False)
    __table_args__=(fk_dataset(),review_check(),review_ref_check(),blocked())

class StatuteEdition(Base,Scoped,Review):
    __tablename__="lre_statute_edition"
    statute_id=ident(True)
    document_id=ident(True)
    version_id=ident(True)
    edition_ref=Column(Text,nullable=True)
    __table_args__=(scoped_fk(["statute_id"],"lre_statute",["statute_id"],"fk_edition_statute"),
        scoped_fk(["document_id","version_id"],"lre_document_version",["document_id","version_id"],"fk_edition_document_version"),
        review_check(),review_ref_check(),blocked())

class Provision(Base,Scoped,Review):
    __tablename__="lre_provision"
    statute_id=ident(True)
    provision_key=ident(True)  # Day 059 stable canonical key; not an operative version.
    parent_key=ident(nullable=True)
    provision_type=Column(String(20),nullable=False)
    number=Column(String(100),nullable=False)
    __table_args__=(scoped_fk(["statute_id"],"lre_statute",["statute_id"],"fk_provision_statute"),
        scoped_fk(["statute_id","parent_key"],"lre_provision",["statute_id","provision_key"],"fk_provision_parent"),
        enumcheck("provision_type",["ARTICLE","SECTION","SUBSECTION","CLAUSE","SUBCLAUSE","EXPLANATION","PROVISO","ILLUSTRATION"],"provision_type"),
        CheckConstraint("(provision_type IN ('SECTION','ARTICLE') AND parent_key IS NULL) OR (provision_type NOT IN ('SECTION','ARTICLE') AND parent_key IS NOT NULL AND parent_key <> provision_key)",name="parent_required"),
        review_check(),review_ref_check(),blocked())

class ProvisionVersion(Base,Scoped,Review):
    __tablename__="lre_provision_version"
    statute_id=ident(True)
    provision_key=ident(True)
    version_id=ident(True)  # Day 059 VERSION record_id if reviewed; otherwise candidate ID.
    source_document_id=ident()
    source_version_id=ident()
    body_sha256=hashcol()
    effective_precision=Column(String(10),nullable=False,server_default="UNKNOWN")
    effective_from=Column(Date,nullable=True)
    effective_to=Column(Date,nullable=True)  # Exclusive. Unknown interval is null.
    reported_year=Column(Integer,nullable=True)
    available_on=Column(Date,nullable=True)  # Distinct knowledge availability cutoff.
    __table_args__=(scoped_fk(["statute_id","provision_key"],"lre_provision",["statute_id","provision_key"],"fk_provision_version_key"),
        scoped_fk(["statute_id","source_document_id","source_version_id"],"lre_statute_edition",["statute_id","document_id","version_id"],"fk_provision_version_edition"),
        UniqueConstraint("tenant_id","dataset_id","statute_id","provision_key","version_id","source_document_id","source_version_id",name="uq_provision_version_source"),
        CheckConstraint("(effective_precision = 'EXACT' AND effective_from IS NOT NULL AND reported_year IS NULL) OR (effective_precision = 'YEAR' AND effective_from IS NULL AND effective_to IS NULL AND reported_year IS NOT NULL) OR (effective_precision = 'UNKNOWN' AND effective_from IS NULL AND effective_to IS NULL AND reported_year IS NULL)",name="precision_preserved"),
        CheckConstraint("effective_to IS NULL OR (effective_from IS NOT NULL AND effective_to > effective_from)",name="effective_interval"),
        CheckConstraint("reported_year IS NULL OR reported_year BETWEEN 1 AND 9999",name="reported_year"),
        sha_check("body_sha256","body_hash"),review_check(),review_ref_check(),blocked(),
        Index("ix_provision_effective","tenant_id","dataset_id","statute_id","provision_key","effective_from"))

class ProvisionVersionSpan(Base,Scoped):
    __tablename__="lre_provision_version_span"
    statute_id=ident(True)
    provision_key=ident(True)
    version_id=ident(True)
    span_id=ident(True)
    source_document_id=ident()
    source_version_id=ident()
    ordinal=Column(Integer,nullable=False)
    __table_args__=(scoped_fk(["statute_id","provision_key","version_id","source_document_id","source_version_id"],"lre_provision_version",
                             ["statute_id","provision_key","version_id","source_document_id","source_version_id"],"fk_provision_span_version"),
        scoped_fk(["source_document_id","source_version_id","span_id"],"lre_page_span",
                  ["document_id","version_id","span_id"],"fk_provision_span_page"),
        UniqueConstraint("tenant_id","dataset_id","statute_id","provision_key","version_id","ordinal",name="uq_provision_span_ordinal"),
        CheckConstraint("ordinal >= 0",name="span_ordinal"))

class Mapping(Base,Scoped,Review):
    __tablename__="lre_mapping"
    mapping_id=ident(True)  # Day 059 CROSSWALK record_id.
    old_statute_id=ident()
    new_statute_id=ident()
    relation=Column(String(20),nullable=False)
    difference_summary=Column(Text,nullable=True)
    automatic_replacement=Column(Boolean,nullable=False,server_default=false())
    __table_args__=(scoped_fk(["old_statute_id"],"lre_statute",["statute_id"],"fk_mapping_old"),
        scoped_fk(["new_statute_id"],"lre_statute",["statute_id"],"fk_mapping_new"),
        UniqueConstraint("tenant_id","dataset_id","mapping_id","old_statute_id","new_statute_id",name="uq_mapping_pair"),
        CheckConstraint("old_statute_id <> new_statute_id",name="distinct_statute"),
        enumcheck("relation",["EXACT","PARTIAL","SPLIT","MERGED","NON_EQUIVALENT","UNCERTAIN"],"relation"),
        CheckConstraint("automatic_replacement = false",name="no_auto_replacement"),
        review_check(),review_ref_check(),blocked())

class MappingMember(Base,Scoped):
    __tablename__="lre_mapping_member"
    mapping_id=ident(True)
    side=Column(String(3),primary_key=True)
    statute_id=ident(True)
    provision_key=ident(True)
    version_id=ident(True)
    old_statute_id=ident()
    new_statute_id=ident()
    __table_args__=(scoped_fk(["mapping_id","old_statute_id","new_statute_id"],"lre_mapping",
                             ["mapping_id","old_statute_id","new_statute_id"],"fk_member_mapping"),
        scoped_fk(["statute_id","provision_key","version_id"],"lre_provision_version",
                  ["statute_id","provision_key","version_id"],"fk_member_version"),
        CheckConstraint("(side='OLD' AND statute_id=old_statute_id) OR (side='NEW' AND statute_id=new_statute_id)",name="side_ownership"))
