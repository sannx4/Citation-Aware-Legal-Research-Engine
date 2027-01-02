"""Day 066 read-only legacy adapters -> isolated PostgreSQL candidate snapshot.

Raw rows are retained for provenance, not as public evidence. Never upgrades
review status or infers dates, legal effects, rights or verified link targets.
"""
from __future__ import annotations
import argparse,csv,hashlib,io,json,re,sys,uuid
from collections import Counter,defaultdict
from dataclasses import dataclass
from pathlib import Path
from sqlalchemy import Table,MetaData,insert,select,func,text
from . import models as m
from .database import postgres_engine,assert_db
from .settings import load_settings
from .migration_ops import HEAD,current,digest,set_schema,compare_group

VERSION="legacy-v1"
ROOT=Path(__file__).resolve().parents[2]
MAX_BYTES=512*1024*1024
SHA=re.compile(r"^[a-fA-F0-9]{64}$")
BASE="data/processed/"
FILES={
 "manifest":("data/raw/manifest_deduped.csv","csv"),
 "statute_manifest":("data/raw/statutes/statute_manifest.csv","csv"),
 "chunks":(BASE+"legal_chunks.jsonl","jsonl"),
 "authorities":(BASE+"canonical_citation_registry.jsonl","jsonl"),
 "citations":(BASE+"citation_treatments_resolved.jsonl","jsonl"),
 "dates":(BASE+"judgment_dates.jsonl","jsonl"),
 "statutes":(BASE+"statute_documents.jsonl","jsonl"),
 "provisions":(BASE+"statute_provisions.jsonl","jsonl"),
}
TOP={"ARTICLE","SECTION"}
CHILD={"SUBSECTION","CLAUSE","SUBCLAUSE","EXPLANATION","PROVISO","ILLUSTRATION"}
ALLOWED={"ARTICLE":CHILD-{"SUBCLAUSE"},"SECTION":CHILD-{"SUBCLAUSE"},
         "SUBSECTION":CHILD-{"SUBSECTION"},"CLAUSE":{"SUBCLAUSE","PROVISO","EXPLANATION","ILLUSTRATION"},
         "SUBCLAUSE":{"PROVISO","EXPLANATION","ILLUSTRATION"},"PROVISO":{"CLAUSE","SUBCLAUSE"},
         "EXPLANATION":{"CLAUSE","SUBCLAUSE"},"ILLUSTRATION":set()}
ACTORS={"COURT","PARTY","QUOTED_AUTHORITY","UNKNOWN"}
TREATMENTS={"FOLLOWED","RELIED_ON","APPROVED","DISTINGUISHED","DOUBTED","OVERRULED","DISAPPROVED","REFERRED_TO","UNKNOWN"}

def hash_bytes(b):return hashlib.sha256(b).hexdigest()
def hash_text(s):return hash_bytes(s.encode("utf-8"))
def fail(reason):raise ValueError(reason)
def ident(v):
    if not isinstance(v,str) or not v.strip() or len(v)>320 or "\x00" in v:fail("invalid_identifier")
    return v
def string(v,*,empty=False):
    if not isinstance(v,str) or (not empty and not v.strip()) or "\x00" in v:fail("invalid_text")
    v.encode("utf-8");return v
def sid(v):
    v=ident(v);return "EVIDENCE_ACT_1872" if v=="IEA_1872" else v
def sha(v):
    if not isinstance(v,str) or not SHA.fullmatch(v):fail("invalid_sha256")
    return v.lower()
def safe_json(v):
    if isinstance(v,str):
        string(v,empty=True)
    elif isinstance(v,dict):
        for k,x in v.items():safe_json(k);safe_json(x)
    elif isinstance(v,list):
        for x in v:safe_json(x)
    elif isinstance(v,int) and not isinstance(v,bool) and v.bit_length()>1024:fail("numeric_value_out_of_range")
    json.dumps(v,allow_nan=False,ensure_ascii=False).encode("utf-8")
def parse_json(s):
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:fail("duplicate_json_key")
            out[k]=v
        return out
    return json.loads(s,object_pairs_hook=unique,parse_constant=lambda _:fail("nonfinite_json"))
def safe_path(root,p):
    p=Path(p)
    if not p.is_absolute():p=root/p
    resolved=p.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():fail("missing_or_outside_source")
    return resolved

@dataclass
class Row:
    path:str; row_number:int; row_sha256:str; kind:str; payload:dict|None
    stable_id:str|None=None; disposition:str="STAGED_ONLY"; reason:str="unprojected_reference"
    def reject(self,reason):self.disposition="QUARANTINED";self.reason=reason
    def ok(self):self.disposition="PROJECTED";self.reason="local_candidate_only"
    def db(self,run):
        reported=None
        if self.payload:
            o=self.payload
            value=o.get("review_state",o.get("edition_state",o.get("status")))
            if isinstance(value,str):reported=value
            elif o.get("needs_review") is True:reported="NEEDS_REVIEW"
            elif o.get("needs_review") is False:reported="REPORTED_NOT_FLAGGED"
        return {"run_id":run,"path":self.path,"row_number":self.row_number,"row_sha256":self.row_sha256,
          "kind":self.kind,"stable_id":self.stable_id,"disposition":self.disposition,"reason":self.reason,
          "reported_review_state":reported,"payload":self.payload}

class Snapshot:
    def __init__(self,root):
        self.root=root.resolve();self.inputs={};self.rows=[];self.total_bytes=0
    def read(self,path,kind,fmt):
        p=safe_path(self.root,path);rel=p.relative_to(self.root).as_posix()
        if rel in self.inputs:fail("duplicate_input_path")
        size=p.stat().st_size
        if size>MAX_BYTES-self.total_bytes:fail("snapshot_size_limit")
        data=p.read_bytes()
        if len(data)>MAX_BYTES-self.total_bytes:fail("snapshot_size_limit")
        self.total_bytes+=len(data)
        self.inputs[rel]={"path":rel,"file_sha256":hash_bytes(data),"byte_count":len(data),"row_count":0}
        if fmt=="binary":return self.inputs[rel]["file_sha256"]
        def add(i,raw_hash,value=None,error=None):
            r=Row(rel,i,raw_hash,kind,None)
            try:
                if error:fail(error)
                if not isinstance(value,dict):fail("expected_object")
                safe_json(value);r.payload=value
            except (ValueError,TypeError,UnicodeError,OverflowError):r.reject(error or "invalid_row")
            self.rows.append(r);self.inputs[rel]["row_count"]+=1
        if fmt=="csv":
            reader=csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline=""),strict=True)
            if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):fail("invalid_csv_header")
            for i,v in enumerate(reader,1):
                bad=None in v or any(x is None for x in v.values())
                add(i,digest(v) if not bad else hash_text(repr(v)),v,"invalid_csv_width" if bad else None)
        else:
            lines=[data] if fmt=="json" else data.splitlines()
            for i,b in enumerate(lines,1):
                try:
                    v=parse_json(b.decode("utf-8-sig" if i==1 else "utf-8"))
                    add(i,hash_bytes(b),v)
                except (ValueError,UnicodeError,TypeError,RecursionError):add(i,hash_bytes(b),error="malformed_json")
        return None
    def pdf(self,filename,folder,recorded):
        file=string(filename)
        if Path(file).name!=file or not re.fullmatch(r"[A-Za-z0-9_. -]+\.pdf",file,re.I) or ".." in file:
            fail("unsafe_pdf_filename")
        p=safe_path(self.root,folder+"/"+file)
        if p.parent!=(self.root/folder).resolve():fail("unsafe_pdf_path")
        rel=p.relative_to(self.root).as_posix()
        actual=self.inputs[rel]["file_sha256"] if rel in self.inputs else self.read(p,"pdf","binary")
        if actual!=sha(recorded):fail("pdf_sha256_mismatch")
        return actual
    def verify(self):
        for rel,v in self.inputs.items():
            p=safe_path(self.root,rel);h=hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
            if h.hexdigest()!=v["file_sha256"] or p.stat().st_size!=v["byte_count"]:fail("input_changed")
    def fingerprint(self):
        return digest({"adapter_version":VERSION,"inputs":[self.inputs[k] for k in sorted(self.inputs)]})

def load_snapshot(root,gate_id=None):
    s=Snapshot(root)
    for kind,(path,fmt) in FILES.items():s.read(path,kind,fmt)
    docs=s.root/BASE/"documents"
    # explicit filenames from manifest; missing extraction stays quarantined via projection
    if docs.is_dir():
        for p in sorted(docs.glob("*.json")):s.read(p,"documents","json")
    if gate_id:
        if not re.fullmatch(r"[0-9a-f]{32}",gate_id):fail("invalid_gate_id")
        p=safe_path(s.root,BASE+"commercial/phase2_gate/"+gate_id+"/report.json")
        report=parse_json(p.read_text(encoding="utf-8"))
        if report.get("status")!="BLOCKED_PHASE2_RELEASE" or report.get("publication_allowed") is not False:fail("unexpected_gate_status")
        # Hash report itself; do not interpret it as permission.
        s.read(p,"gate_report","json")
        # Compare the selected run's frozen inputs to today's base inputs;
        # do not associate stale candidate QA output with changed material.
        frozen_path=p.parent/"input_hashes_after.json"
        s.read(frozen_path,"gate_frozen_inputs","json")
        frozen=parse_json(frozen_path.read_text(encoding="utf-8"))
        for kind,(rel,fmt) in FILES.items():
            if rel in frozen:
                info=frozen[rel]
                if not info.get("exists") or info.get("sha256")!=s.inputs[rel]["file_sha256"]:
                    fail("gate_inputs_changed_rerun_day_060")
        for key,name in (("nested-qa","nested_link_candidates.jsonl"),("crosswalk-candidates","statute_crosswalk_candidates.jsonl"),
                         ("link-qa","statute_link_candidates.jsonl"),("graph","statute_reference_edges.jsonl")):
            record=report["qa_commands"][key]
            if record["returncode"]!=0:fail("gate_qa_failed")
            out=Path(record["result"]["output"])
            if not out.is_absolute():out=s.root/out
            allowed=(s.root/BASE/"commercial/statute_validation"/key).resolve()
            p=safe_path(s.root,out/name)
            if p.parent.parent!=allowed or not re.fullmatch(r"[a-f0-9]{32}",p.parent.name):fail("invalid_gate_output_path")
            s.read(p,key,"jsonl")
    return s

def identity(kind,v):
    if kind in {"manifest","documents","dates"}:return ident(v.get("document_id"))
    if kind in {"statute_manifest","statutes"}:return sid(v.get("statute_id"))
    if kind=="chunks":return json.dumps([ident(v.get("document_id")),ident(v.get("chunk_id"))],ensure_ascii=True)
    if kind=="authorities":return ident(v.get("case_id") or v.get("canonical_case_id"))
    if kind=="citations":
        ident(v.get("document_id"));string(v.get("citation_text"))
        # Old resolver does not always provide a mention ID; preserve exact row fingerprint.
        up=v.get("mention_id") or v.get("citation_id")
        return json.dumps([ident(v.get("document_id")),ident(up) if up else digest(v)],ensure_ascii=True)
    if kind=="provisions":return json.dumps([sid(v.get("statute_id")),ident(v.get("provision_id"))],ensure_ascii=True)
    if kind in {"nested-qa","link-qa"}:return ident(v.get("mention_id"))
    if kind=="crosswalk-candidates":return ident(v.get("old_key"))
    return digest(v)

def review_fields():return {"review_state":"NEEDS_REVIEW","publication_allowed":False}
def positive_int_or_none(v):
    return v if type(v) is int and 0<v<=2147483647 else None

class Projection:
    """Build referentially closed candidate rows without touching the database."""
    def __init__(self,s):
        self.s=s;self.groups=defaultdict(dict);self.tables=defaultdict(list);self.documents={};self.chunks={};self.editions={}
    def put(self,model,**values):
        self.tables[model.__tablename__].append(values)
    def index(self):
        by=defaultdict(list)
        for r in self.s.rows:
            if r.payload is None:continue
            try:
                v=r.payload
                if v.get("synthetic") is True or any(str(v.get(k,"")).upper().startswith(("SYNTH","FIXTURE")) for k in ("document_id","statute_id","case_id")):
                    fail("synthetic_not_allowed_in_legacy_snapshot")
                key=identity(r.kind,v);r.stable_id=key
                by[r.kind,key].append(r)
            except (ValueError,TypeError,UnicodeError):r.reject("invalid_or_synthetic_identity")
        for (kind,key),rows in by.items():
            if len({digest(r.payload) for r in rows})>1:
                for r in rows:r.reject("conflicting_duplicate_id")
                continue
            self.groups[kind][key]=rows[0]
            for r in rows[1:]:r.disposition="DUPLICATE";r.reason="identical_payload"
    def doc(self,key,r,manifest,folder,kind):
        v=r.payload;mr=manifest.get(key)
        if mr is None:fail("manifest_missing_or_ambiguous")
        metadata=mr.payload
        if metadata.get("file_name")!=v.get("file_name"):fail("manifest_filename_mismatch")
        h=self.s.pdf(v.get("file_name"),folder,v.get("sha256"))
        source=string(v.get("source") or metadata.get("source") or ("statute_local" if kind=="STATUTE" else "local"))
        source_id="legacy-source-"+hash_text(source)
        did=key if kind=="JUDGMENT" else "statute:"+key
        ident(did)
        title=v.get("title") or metadata.get("title")
        if kind=="STATUTE":title=string(title)
        elif title is not None:title=string(title,empty=True)
        version="pdf-"+h
        if did in self.documents:fail("document_id_collision")
        if source_id not in {x["source_id"] for x in self.tables[m.Source.__tablename__]}:
            self.put(m.Source,source_id=source_id,access_scope="UNVERIFIED",**review_fields())
        self.put(m.Document,document_id=did,source_id=source_id,document_type=kind,title=title,**review_fields())
        self.put(m.DocumentVersion,document_id=did,version_id=version,pdf_sha256=h,
                 page_count=positive_int_or_none(v.get("pages") or v.get("page_count")),**review_fields())
        self.documents[did]=(version,h)
        mr.ok();r.ok()
        if kind=="STATUTE":
            self.put(m.Statute,statute_id=key,title=title,**review_fields())
            self.put(m.StatuteEdition,statute_id=key,document_id=did,version_id=version,**review_fields())
            self.editions[key]=(did,version)
    def apply(self):
        self.index()
        for kinds in (("documents","manifest","data/raw/sample_cases","JUDGMENT"),("statutes","statute_manifest","data/raw/statutes","STATUTE")):
            for key,r in sorted(self.groups[kinds[0]].items()):
                try:self.doc(key,r,self.groups[kinds[1]],kinds[2],kinds[3])
                except (ValueError,TypeError,OSError,UnicodeError) as e:r.reject(str(e) if isinstance(e,ValueError) and re.fullmatch(r"[a-z_]+",str(e)) else "document_invalid")
        for kind in ("manifest","statute_manifest"):
            for r in self.groups[kind].values():
                if r.disposition!="PROJECTED":r.reject("no_verified_local_bytes_and_extraction")
        for r in self.groups["chunks"].values():
            v=r.payload
            try:
                did=ident(v["document_id"]);cid=ident(v["chunk_id"])
                if did not in self.documents:fail("document_version_unresolved")
                t=string(v.get("text") if "text" in v else v.get("chunk_text"))
                version,h=self.documents[did]
                if v.get("pdf_sha256") and sha(v["pdf_sha256"])!=h:fail("chunk_pdf_hash_mismatch")
                # Legacy global offsets are not page-relative; retain raw and leave nullable core offsets.
                ch=hash_text(t)
                if v.get("text_sha256") and sha(v["text_sha256"])!=ch:fail("chunk_text_hash_mismatch")
                self.put(m.Chunk,document_id=did,version_id=version,chunk_id=cid,chunk_text=t,text_sha256=ch,**review_fields())
                self.chunks[did,cid]=t;r.ok()
            except (ValueError,TypeError,KeyError,UnicodeError):r.reject("chunk_invalid_or_parent_unresolved")
        for key,r in self.groups["authorities"].items():
            try:
                name=r.payload.get("canonical_name")
                if name is not None:name=string(name,empty=True)
                self.put(m.Authority,case_id=key,canonical_name=name,**review_fields());r.ok()
            except (ValueError,TypeError,UnicodeError):r.reject("authority_invalid")
        for r in self.groups["citations"].values():
            v=r.payload
            try:
                did=ident(v["document_id"]);citation=string(v.get("citation_text"))
                version,_=self.documents[did]
                mid=ident(v.get("mention_id") or v.get("citation_id") or "legacy-"+digest(v))
                actor=v.get("treatment_actor") or v.get("actor") or "UNKNOWN"
                treatment=v.get("treatment") or "UNKNOWN"
                if actor not in ACTORS or treatment not in TREATMENTS:fail("unrecognized_treatment")
                cid=v.get("chunk_id")
                if not isinstance(cid,str) or (did,cid) not in self.chunks:cid=None
                # Even if the upstream ID is a canonical cluster, it is not a verified target.
                self.put(m.Citation,document_id=did,version_id=version,mention_id=mid,chunk_id=cid,citation_text=citation,**review_fields())
                self.put(m.TreatmentEvent,event_id="legacy-event-"+digest(v),document_id=did,version_id=version,mention_id=mid,actor=actor,treatment=treatment,**review_fields());r.ok()
            except (ValueError,KeyError,TypeError,UnicodeError):r.reject("citation_invalid_or_parent_unresolved")
        self.provisions()
        for r in self.groups["dates"].values():
            r.reason="reported_date_evidence_only"
        for kind in ("nested-qa","link-qa","crosswalk-candidates","graph"):
            for r in self.groups[kind].values():r.reason="candidate_link_only_no_verified_target"
        return self
    def provisions(self):
        pending={};units=defaultdict(list)
        for _,r in self.groups["provisions"].items():
            v=r.payload
            try:
                s=sid(v["statute_id"]);key=ident(v["provision_id"]);kind=v.get("provision_type")
                if kind in {"PART","CHAPTER","SCHEDULE"}:r.reason="structural_node_only";continue
                if kind not in TOP|CHILD or s not in self.editions:fail("unresolved_statute_or_type")
                raw_number=v.get("number")
                if not isinstance(raw_number,(int,str)) or isinstance(raw_number,bool):fail("invalid_provision_number")
                number=string(str(raw_number))
                if len(number)>100:fail("invalid_provision_number")
                body=string(v.get("text"),empty=True);parent=v.get("parent_provision_id")
                if kind in TOP:parent=None # structural parents not legal parent links
                else:parent=ident(parent)
                units[s,kind,number.strip().upper(),parent].append((s,key))
                pending[s,key]=(r,kind,number,body,parent)
            except (ValueError,KeyError,TypeError,UnicodeError):r.reject("invalid_provision_candidate")
        for ids in units.values():
            if len(ids)>1:
                for k in ids:
                    pending.pop(k)[0].reject("ambiguous_hierarchy_unit")
        done={}
        # Topological insertion; invalid, missing and cyclic parents stay in quarantine.
        while pending:
            moved=False
            for k,(r,kind,number,body,parent) in list(pending.items()):
                s,key=k
                if parent is not None and (s,parent) not in done:continue
                if parent is not None and kind not in ALLOWED.get(done[s,parent],set()):
                    r.reject("invalid_parent_type");pending.pop(k);moved=True;continue
                did,vid=self.editions[s]
                self.put(m.Provision,statute_id=s,provision_key=key,parent_key=parent,number=number,provision_type=kind,**review_fields())
                self.put(m.ProvisionVersion,statute_id=s,provision_key=key,version_id="legacy-pv-"+digest({"row":r.payload,"pdf":vid}),
                    source_document_id=did,source_version_id=vid,body_sha256=hash_text(body),**review_fields())
                done[k]=kind;r.ok();pending.pop(k);moved=True
            if not moved:
                for r,*_ in pending.values():r.reject("missing_or_cyclic_parent")
                break

def counts(p):
    return {"input_rows":len(p.s.rows),"by_disposition":dict(Counter(r.disposition for r in p.s.rows)),
            "by_kind":dict(Counter(r.kind for r in p.s.rows)),"quarantine_reasons":dict(Counter(r.reason for r in p.s.rows if r.disposition=="QUARANTINED")),
            "projection_tables":{k:len(v) for k,v in sorted(p.tables.items())},
            "input_files":len(p.s.inputs),"publication_allowed":False,"verified_legal_links":0}

def batches(c,table,rows):
    for i in range(0,len(rows),250):c.execute(insert(table),rows[i:i+250])

def ledger_tables(c):
    meta=MetaData()
    return tuple(Table(k,meta,autoload_with=c) for k in ("commercial_load_run","commercial_load_input","commercial_load_row"))
def reconcile(c,p,run_id,scope,table_group=None):
    runs,inputs,rows=table_group or ledger_tables(c)
    rc=counts(p)
    got=dict(c.execute(select(rows.c.disposition,func.count()).where(rows.c.run_id==run_id).group_by(rows.c.disposition)).all())
    if got!=rc["by_disposition"]:fail("row_reconciliation_failed")
    stored={v["path"]:{k:v[k] for k in ("path","file_sha256","byte_count","row_count")} for v in c.execute(select(inputs).where(inputs.c.run_id==run_id)).mappings()}
    if stored!=p.s.inputs:fail("input_reconciliation_failed")
    # independently check each staged row and each core scoped table count.
    expected={(r.path,r.row_number):(r.row_sha256,r.disposition,r.stable_id,r.reason,r.payload,r.db(run_id)["reported_review_state"]) for r in p.s.rows}
    observed={(r.path,r.row_number):(r.row_sha256,r.disposition,r.stable_id,r.reason,r.payload,r.reported_review_state) for r in c.execute(select(rows).where(rows.c.run_id==run_id))}
    if observed!=expected:fail("staged_row_reconciliation_failed")
    for t in m.Base.metadata.sorted_tables:
        if "dataset_id" not in t.c or t.name==m.Dataset.__tablename__:continue
        actual=c.execute(select(func.count()).select_from(t).where(t.c.tenant_id==scope["tenant_id"],t.c.dataset_id==scope["dataset_id"])).scalar_one()
        if actual!=len(p.tables.get(t.name,[])):fail("projection_count_mismatch")
        expected_rows=p.tables.get(t.name,[])
        if expected_rows:
            observed={tuple(x[k.name] for k in t.primary_key.columns):x for x in c.execute(select(t).where(t.c.tenant_id==scope["tenant_id"],t.c.dataset_id==scope["dataset_id"])).mappings()}
            for values in expected_rows:
                combined={**scope,**values}
                hit=observed.get(tuple(combined[k.name] for k in t.primary_key.columns))
                if hit is None or any(hit[k]!=v for k,v in combined.items()):fail("projection_identity_or_value_mismatch")
                if "publication_allowed" in hit and hit["publication_allowed"] is not False:fail("projection_publication_state_mismatch")
    return rc

def persist(c,p,*,tenant="local-legacy",inject_failure=False):
    # Transactions owned by caller. Schema and permission enforced by explicit CLI.
    ident(tenant);run_table,inp,row_table=ledger_tables(c)
    snap=p.s.fingerprint();ds="legacy-"+snap
    scope={"tenant_id":tenant,"dataset_id":ds}
    p.s.verify()
    c.execute(text("SELECT pg_advisory_xact_lock(:k)"),{"k":66066066})
    existing=c.execute(select(run_table).where(run_table.c.tenant_id==tenant,run_table.c.snapshot_sha256==snap,run_table.c.adapter_version==VERSION)).mappings().first()
    if existing:
        r=reconcile(c,p,existing["run_id"],scope,(run_table,inp,row_table))
        p.s.verify()
        return {**r,"status":"UNCHANGED","run_id":existing["run_id"],"dataset_id":ds,"snapshot_sha256":snap}
    if not c.execute(select(m.Tenant.tenant_id).where(m.Tenant.tenant_id==tenant)).first():
        c.execute(insert(m.Tenant).values(tenant_id=tenant,label="Unverified local legacy corpus"))
    c.execute(insert(m.Dataset).values(**scope,kind="LOCAL_UNVERIFIED"))
    run=uuid.uuid4().hex
    rc=counts(p)
    c.execute(insert(run_table).values(run_id=run,**scope,snapshot_sha256=snap,adapter_version=VERSION,counts=rc))
    batches(c,inp,[{"run_id":run,**v} for v in p.s.inputs.values()])
    batches(c,row_table,[r.db(run) for r in p.s.rows])
    # Definitions in FK order; provision self-references in topological order.
    for t in m.Base.metadata.sorted_tables:
        if t.name not in p.tables:continue
        values=[{**scope,**v} for v in p.tables[t.name]]
        # SQLAlchemy executemany groups require matching keys; our rows are homogeneous.
        batches(c,t,values)
    if inject_failure:raise RuntimeError("synthetic_test_interruption")
    result=reconcile(c,p,run,scope,(run_table,inp,row_table));p.s.verify()
    return {**result,"status":"IMPORTED_LOCAL_CANDIDATES","run_id":run,"dataset_id":ds,"snapshot_sha256":snap}

def prepare(root,gate_id=None):
    p=Projection(load_snapshot(root,gate_id)).apply()
    p.s.verify();return p

def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("command",choices=["plan","load"])
    a.add_argument("--root",type=Path,default=ROOT);a.add_argument("--gate-run-id")
    args=a.parse_args(argv);engine=None;committed=False
    try:
        root=args.root.resolve()
        p=prepare(root,args.gate_run_id)
        result={**counts(p),"snapshot_sha256":p.s.fingerprint(),"status":"PLAN_ONLY"}
        if args.command=="load":
            s=load_settings(root)
            if s.mode!="research":fail("research_profile_required")
            engine=postgres_engine(s)
            with engine.begin() as c:
                assert_db(c,s);set_schema(c,"public")
                if current(c,"public")!=HEAD:fail("migration_required")
                for k in ("baseline","intake"):compare_group(c,"public",k)
                c.exec_driver_sql("SET LOCAL statement_timeout = '120s'")
                result=persist(c,p)
            committed=True
        # Results contain aggregate counts and hashes, not corpus text or secrets.
        folder=root/"data/processed/commercial/backend_loader"/uuid.uuid4().hex
        folder.mkdir(parents=True,exist_ok=False)
        (folder/"report.json").write_text(json.dumps(result,indent=2,ensure_ascii=True)+"\n",encoding="utf-8")
        (folder/"input_hashes.json").write_text(json.dumps(p.s.inputs,indent=2)+"\n",encoding="utf-8")
        if args.command=="plan":
            with (folder/"review_queue.jsonl").open("w",encoding="utf-8") as f:
                for r in p.s.rows:
                    if r.disposition in {"QUARANTINED","DUPLICATE","STAGED_ONLY"}:
                        f.write(json.dumps({k:v for k,v in r.db(None).items() if k!="payload"})+"\n")
        print(json.dumps({**result,"output":str(folder)},indent=2));return 0
    except Exception as e:
        print("LOAD REPORT FAILED AFTER COMMIT:" if committed else "LOAD BLOCKED:",type(e).__name__,
              "; rerun identical load to reconcile." if committed else "; check inputs and migration. No legacy files changed.",file=sys.stderr);return 2
    finally:
        if engine is not None:engine.dispose()
if __name__=="__main__":raise SystemExit(main())
