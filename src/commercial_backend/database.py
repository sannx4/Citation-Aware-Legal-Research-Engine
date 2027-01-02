"""Local PostgreSQL projection DDL. Day 064 owns actual migrations.

No automatic schema mutation on import or connection. Explicit init creates
only this dedicated developer schema; never drops or alters existing tables.
"""
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.schema import CreateTable, CreateIndex
from sqlalchemy.dialects import postgresql
from .models import Base, SCHEMA_VERSION

def postgres_engine(settings):
    settings.require_live()
    url=URL.create("postgresql+psycopg",username=settings.postgres_user,
                   password=settings.postgres_password.get_secret_value(),host=settings.postgres_host,
                   port=settings.postgres_port,database=settings.postgres_db)
    return create_engine(url,connect_args={"connect_timeout":settings.connect_timeout},
                         pool_pre_ping=True,pool_size=2,max_overflow=0,hide_parameters=True)

def assert_db(connection,settings):
    db=connection.execute(text("SELECT current_database()")).scalar_one()
    if db!=settings.postgres_db: raise ValueError("unexpected_database")

def ddl():
    dialect=postgresql.dialect()
    return "\n\n".join(str(item.compile(dialect=dialect)).strip()+";" for table in Base.metadata.sorted_tables
                         for item in [CreateTable(table),*(CreateIndex(i) for i in sorted(table.indexes,key=lambda t:t.name))])

def schema_state(connection):
    i=inspect(connection)
    present=set(i.get_table_names())
    expected=set(Base.metadata.tables)
    missing=sorted(expected-present)
    unexpected=sorted(t for t in present-expected if t.startswith("lre_"))
    mismatches=[]
    for table in Base.metadata.sorted_tables:
        if table.name not in present:continue
        observed={c["name"]:c for c in i.get_columns(table.name)}
        if set(observed)!=set(table.columns.keys()):
            mismatches.append(table.name+":columns")
        for c in table.columns:
            if c.name in observed and observed[c.name]["nullable"]!=c.nullable:
                mismatches.append(table.name+":"+c.name+":nullable")
        pk=set(i.get_pk_constraint(table.name).get("constrained_columns") or [])
        if pk!={c.name for c in table.primary_key.columns}:mismatches.append(table.name+":primary_key")
        desired_fk={(tuple(e.parent.name for e in c.elements),c.referred_table.name,tuple(e.column.name for e in c.elements)) for c in table.foreign_key_constraints}
        actual_fk={(tuple(c["constrained_columns"]),c["referred_table"],tuple(c["referred_columns"])) for c in i.get_foreign_keys(table.name)}
        if desired_fk!=actual_fk:mismatches.append(table.name+":foreign_keys")
        desired_unique={frozenset(c.columns.keys()) for c in table.constraints if c.__class__.__name__=="UniqueConstraint"}
        actual_unique={frozenset(c["column_names"]) for c in i.get_unique_constraints(table.name)}
        if desired_unique!=actual_unique:mismatches.append(table.name+":unique_constraints")
        desired_checks={c.name for c in table.constraints if c.__class__.__name__=="CheckConstraint"}
        actual_checks={c["name"] for c in i.get_check_constraints(table.name)}
        if desired_checks!=actual_checks:mismatches.append(table.name+":check_constraint_names")
    return {"schema_version":SCHEMA_VERSION,"expected_tables":len(expected),"present_tables":len(expected&present),
            "missing":missing,"unexpected_owned_tables":unexpected,"mismatches":mismatches,
            "status":"EMPTY" if not(expected&present) and not unexpected else
              "STRUCTURE_MATCH" if not missing and not mismatches and not unexpected else "SCHEMA_DRIFT",
            "note":"Initial structure check only; migration, privileges, RLS and full constraint semantic audit are future work."}

def init_schema(settings):
    engine=postgres_engine(settings)
    try:
        with engine.begin() as connection:
            assert_db(connection,settings)
            old=schema_state(connection)
            if old["status"]=="SCHEMA_DRIFT":raise ValueError("schema_drift_use_future_migration")
            if old["status"]=="EMPTY":
                Base.metadata.create_all(connection)
            result=schema_state(connection)
            if result["status"]!="STRUCTURE_MATCH":raise ValueError("schema_init_verification_failed")
            return {**result,"created":old["status"]=="EMPTY","publication_allowed":False}
    finally:engine.dispose()
