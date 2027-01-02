"""Guarded PostgreSQL-only Alembic migration entry point.

The old public lre_ tables remain intact. No destructive downgrade or stamp.
"""
from __future__ import annotations
import argparse, hashlib, json, re, sys
from pathlib import Path
from uuid import uuid4
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from .database import postgres_engine, assert_db
from .settings import load_settings

ROOT=Path(__file__).resolve().parents[2]
MIGRATIONS=Path(__file__).with_name("migrations")
HEAD="066_intake"
LOCK=64066063
SAFE_SCHEMA=re.compile(r"^[a-z][a-z0-9_]{0,62}$")
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()

def load_statements(kind):
    return json.loads((MIGRATIONS/("baseline_063.json" if kind=="baseline" else "ingest_066.sql.json")).read_text(encoding="utf-8"))

def quote_schema(s):
    if not SAFE_SCHEMA.fullmatch(s):raise ValueError("invalid_schema")
    return '"'+s+'"'

def set_schema(c,s):
    c.exec_driver_sql("SET LOCAL search_path TO "+quote_schema(s)+", pg_catalog")

def active_schema(c):
    return c.execute(text("SELECT current_schema()")).scalar_one()

def table_names(c,s):
    return set(c.execute(text("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname=:s"),{"s":s}).scalars())

def expected_names(kind):
    return {re.match(r"CREATE TABLE\s+([a-z_]+)",x).group(1) for x in load_statements(kind) if x.startswith("CREATE TABLE")}

def catalog(c,s,names):
    # Reflect real types, nullability/defaults, constraint expressions, indexes.
    # For cross-object expressions the matching schema is on search_path.
    set_schema(c,s)
    rows={}
    for name in sorted(names):
        params={"s":s,"t":name}
        cols=c.execute(text("""SELECT a.attname, format_type(a.atttypid,a.atttypmod), a.attnotnull,
              pg_get_expr(d.adbin,d.adrelid), a.attidentity, a.attgenerated
            FROM pg_attribute a JOIN pg_class t ON t.oid=a.attrelid JOIN pg_namespace n ON n.oid=t.relnamespace
            LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
            WHERE n.nspname=:s AND t.relname=:t AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum"""),params).all()
        constraints=c.execute(text("""SELECT q.conname,q.contype,pg_get_constraintdef(q.oid),q.convalidated,q.condeferrable,q.condeferred
          FROM pg_constraint q JOIN pg_class t ON t.oid=q.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
          WHERE n.nspname=:s AND t.relname=:t ORDER BY q.conname"""),params).all()
        indexes=c.execute(text("""SELECT x.relname,pg_get_indexdef(x.oid),i.indisvalid,i.indisready
           FROM pg_index i JOIN pg_class t ON t.oid=i.indrelid JOIN pg_class x ON x.oid=i.indexrelid
           JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname=:s AND t.relname=:t ORDER BY x.relname"""),params).all()
        # index DDL qualifies table with schema; constraint definitions may also qualify same-schema refs.
        def clean(result):
            return [[v.replace('"'+s+'".','<schema>.').replace(s+'.','<schema>.') if isinstance(v,str) else v for v in r] for r in result]
        rows[name]={"columns":clean(cols),"constraints":clean(constraints),"indexes":clean(indexes)}
    return rows

def execute_ddl(c,statements):
    for stmt in statements:c.exec_driver_sql(stmt)

def expected_catalog(c,target,kind):
    # Temporary isolated schema made from frozen DDL, dropped in same transaction.
    shadow="lre_migration_check_"+uuid4().hex
    c.exec_driver_sql("CREATE SCHEMA "+quote_schema(shadow))
    set_schema(c,shadow)
    execute_ddl(c,load_statements("baseline"))
    if kind=="intake":execute_ddl(c,load_statements("intake"))
    result=catalog(c,shadow,expected_names(kind))
    set_schema(c,target)
    c.exec_driver_sql("DROP SCHEMA "+quote_schema(shadow)+" CASCADE")
    return result

def compare_group(c,s,kind):
    names=expected_names(kind)
    actual=table_names(c,s)
    observed={x for x in actual if x.startswith("lre_" if kind=="baseline" else "commercial_load_")}
    if observed!=names:raise ValueError(kind+"_missing_or_unexpected_tables")
    want=expected_catalog(c,s,kind)
    got=catalog(c,s,names)
    if got!=want:raise ValueError(kind+"_catalog_drift_forward_review_required")
    return digest(got)

def adopt_or_create(c,statements,kind):
    s=active_schema(c)
    prefix="lre_" if kind=="baseline" else "commercial_load_"
    observed={x for x in table_names(c,s) if x.startswith(prefix)}
    if not observed:execute_ddl(c,statements)
    compare_group(c,s,kind)

def current(c,s):
    if "alembic_version" not in table_names(c,s):return None
    rows=c.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if len(rows)!=1 or rows[0] not in {"064_baseline",HEAD}:raise ValueError("unexpected_alembic_revision")
    return rows[0]

def configure(c):
    cfg=Config()
    cfg.set_main_option("script_location",str(MIGRATIONS))
    cfg.attributes["connection"]=c
    return cfg

def migration(c,operation="upgrade",schema="public"):
    if c.dialect.name!="postgresql":raise ValueError("postgresql_required")
    set_schema(c,schema)
    c.execute(text("SELECT pg_advisory_xact_lock(:k)"),{"k":LOCK})
    c.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    c.exec_driver_sql("SET LOCAL statement_timeout = '60s'")
    before=current(c,schema)
    if operation=="upgrade":
        if before is not None:compare_group(c,schema,"baseline")
        if before==HEAD:compare_group(c,schema,"intake")
        command.upgrade(configure(c),"head")
    now=current(c,schema)
    if now!=HEAD:raise ValueError("migration_required")
    checks={k:compare_group(c,schema,k) for k in ("baseline","intake")}
    return {"status":"MIGRATION_VERIFIED","previous_revision":before,"revision":now,
            "schema_checksums":checks,"frozen_ddl_sha256":{k:digest(load_statements(k)) for k in checks},
            "publication_allowed":False}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["upgrade","check"])
    p.add_argument("--root",type=Path,default=ROOT)
    a=p.parse_args(argv)
    engine=None;committed=False
    try:
        s=load_settings(a.root.resolve());engine=postgres_engine(s)
        with engine.begin() as c:
            assert_db(c,s);r=migration(c,a.command)
        committed=True
        folder=a.root.resolve()/"data/processed/commercial/backend_migrations"/uuid4().hex
        folder.mkdir(parents=True,exist_ok=False)
        (folder/"report.json").write_text(json.dumps(r,indent=2)+"\n",encoding="utf-8")
        print(json.dumps({**r,"output":str(folder)},indent=2));return 0
    except Exception as e:
        print("MIGRATION REPORT FAILED AFTER COMMIT:" if committed else "MIGRATION BLOCKED:",type(e).__name__,
              "; rerun check." if committed else "; failed transaction was not committed by this command. Follow runbook; do not stamp or downgrade.",file=sys.stderr)
        return 2
    finally:
        if engine is not None:engine.dispose()
if __name__=="__main__":raise SystemExit(main())
