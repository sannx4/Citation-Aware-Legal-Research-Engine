"""Additive local API migration. Service role is neither owner nor BYPASSRLS.
Legacy owner/migration workflows intentionally keep their existing access."""
from __future__ import annotations
import json, secrets, re
from pathlib import Path
from contextlib import asynccontextmanager
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from .models import Base
from .migration_ops import current,HEAD,compare_group,set_schema

ROLE="legal_research_api"
SCHEMA="commercial_service"
ENV=Path("data/processed/commercial/backend_env/service.local.json")
TABLES=tuple(sorted(t.name for t in Base.metadata.tables.values() if "tenant_id" in t.c and "dataset_id" in t.c))
READ_TABLES=("lre_dataset","lre_source","lre_document","lre_document_version","lre_chunk")
PRED="tenant_id = nullif(current_setting('legal.tenant',true),'') AND dataset_id = nullif(current_setting('legal.dataset',true),'')"
SQL=Path(__file__).with_name("service_schema_071.sql")
def private_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    # exclusive create: do not silently replace an established secret
    import os
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(data,f,indent=2)

def config(root):
    p=root/ENV
    if not p.resolve().is_relative_to(root.resolve()):raise ValueError("config_outside_root")
    d=json.loads(p.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",d["password"]):raise ValueError("service_secret_invalid")
    if d.get("profile")!="local_research":raise ValueError("unsupported_profile")
    return d

def role_audit(c,require_login=True):
    r=c.execute(text("SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication,rolinherit,rolcanlogin FROM pg_roles WHERE rolname=:r"),{"r":ROLE}).first()
    if not r or any(r[:6]) or (require_login and not r[6]):raise ValueError("unsafe_service_role")
    if c.execute(text("SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=:r"),{"r":ROLE}).scalar_one():raise ValueError("service_role_membership")
    if c.execute(text("SELECT count(*) FROM pg_class t JOIN pg_roles r ON r.oid=t.relowner WHERE r.rolname=:r"),{"r":ROLE}).scalar_one():raise ValueError("service_role_owns_objects")

def install(c,password,*,vector=False):
    set_schema(c,"public")
    if current(c,"public")!=HEAD:raise ValueError("require_066_intake")
    for group in ("baseline","intake"):compare_group(c,"public",group)
    c.execute(text("SELECT pg_advisory_xact_lock(67071071)"))
    exists=c.execute(text("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=:r)"),{"r":ROLE}).scalar_one()
    if exists:role_audit(c)
    else:
        # quote_literal from server; generated password contains only safe URL characters.
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",password):raise ValueError("invalid_password")
        c.exec_driver_sql(f"CREATE ROLE {ROLE} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT PASSWORD '{password}'")
    role_audit(c)
    c.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    c.exec_driver_sql(f"REVOKE CREATE ON SCHEMA public FROM {ROLE}")
    # Owner remains able to run Day 064-066 operations. Restrictive policy bounds
    # other permissive policies, and the positive policy permits exactly this scope.
    for t in TABLES:
        c.exec_driver_sql(f"ALTER TABLE public.{t} ENABLE ROW LEVEL SECURITY")
        for name in ("commercial_scope_allow","commercial_scope_guard"):
            c.exec_driver_sql(f"DROP POLICY IF EXISTS {name} ON public.{t}")
        c.exec_driver_sql(f"CREATE POLICY commercial_scope_allow ON public.{t} AS PERMISSIVE FOR SELECT TO {ROLE} USING ({PRED})")
        c.exec_driver_sql(f"CREATE POLICY commercial_scope_guard ON public.{t} AS RESTRICTIVE FOR ALL TO {ROLE} USING ({PRED}) WITH CHECK ({PRED})")
        c.exec_driver_sql(f"REVOKE ALL ON public.{t} FROM {ROLE}")
        if t in READ_TABLES:c.exec_driver_sql(f"GRANT SELECT ON public.{t} TO {ROLE}")
    # No implicit owner role; all other core and legacy ledgers explicitly denied.
    c.exec_driver_sql(f"REVOKE ALL ON public.lre_tenant,public.commercial_load_run,public.commercial_load_input,public.commercial_load_row FROM {ROLE}")
    for stmt in SQL.read_text(encoding="utf-8").split("-- statement"):
        if stmt.strip():c.exec_driver_sql(stmt.strip())
    if vector:
        from .vector_store import install_vector
        install_vector(c)
    result=audit(c)
    return result

def audit(c):
    role_audit(c)
    for table in (*TABLES,"lre_tenant","commercial_load_run","commercial_load_input","commercial_load_row"):
        full="public."+table
        p=c.execute(text("SELECT has_table_privilege(:r,:t,'SELECT'),has_table_privilege(:r,:t,'INSERT'),has_table_privilege(:r,:t,'UPDATE'),has_table_privilege(:r,:t,'DELETE'),has_table_privilege(:r,:t,'TRUNCATE'),has_table_privilege(:r,:t,'REFERENCES'),has_table_privilege(:r,:t,'TRIGGER')"),{"r":ROLE,"t":full}).one()
        if p[0]!=(table in READ_TABLES) or any(p[1:]):raise ValueError("unexpected_core_privileges")
        if table in TABLES:
            enabled=c.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:t)"),{"t":full}).scalar_one()
            if not enabled:raise ValueError("rls_disabled")
            policies=c.execute(text("SELECT policyname,permissive,cmd,roles::text,qual,with_check FROM pg_policies WHERE schemaname='public' AND tablename=:t AND policyname IN ('commercial_scope_allow','commercial_scope_guard')"),{"t":table}).all()
            by_name={x[0]:x for x in policies}
            guard=by_name.get("commercial_scope_guard");allow=by_name.get("commercial_scope_allow")
            if not guard or not allow or guard[1:4]!=("RESTRICTIVE","ALL","{legal_research_api}") or allow[1:4]!=("PERMISSIVE","SELECT","{legal_research_api}"):raise ValueError("scope_policy_missing")
            # PostgreSQL deparses the same predicate in both policies. Check
            # matching read and write conditions and required scope terms.
            if guard[4]!=allow[4] or guard[4]!=guard[5] or not all(x in guard[4] for x in ("legal.tenant","legal.dataset","tenant_id","dataset_id","current_setting")):raise ValueError("scope_policy_drift")
    return {"status":"SERVICE_SECURITY_VERIFIED","service_role":ROLE,"rls_tables":len(TABLES),"read_tables":len(READ_TABLES),"publication_allowed":False}

def engine(settings,cfg):
    settings.require_live()
    if settings.mode!="research":raise ValueError("local_research_only")
    url=URL.create("postgresql+psycopg",username=ROLE,password=cfg["password"],host=settings.postgres_host,port=settings.postgres_port,database=settings.postgres_db)
    return create_async_engine(url,pool_size=2,max_overflow=0,pool_pre_ping=True,pool_timeout=5,hide_parameters=True,
        connect_args={"connect_timeout":settings.connect_timeout,"options":"-c statement_timeout=15000 -c lock_timeout=5000 -c search_path=public,pg_catalog"})

@asynccontextmanager
async def transaction(eng,scope=None):
    maker=async_sessionmaker(eng,expire_on_commit=False)
    async with maker() as s:
        async with s.begin():
            r=(await s.execute(text("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"))).one()
            if r[0]!=ROLE or r[1] or r[2]:raise ValueError("wrong_service_role")
            await s.execute(text("SELECT set_config('legal.tenant',:t,true),set_config('legal.dataset',:d,true)"),{"t":scope.tenant_id,"d":scope.dataset_id} if scope else {"t":"","d":""})
            yield s

def ensure_config(root):
    p=root/ENV
    if not p.exists():private_json(p,{"profile":"local_research","password":secrets.token_urlsafe(48),"ticket_secret":secrets.token_urlsafe(48)})
    return config(root)
