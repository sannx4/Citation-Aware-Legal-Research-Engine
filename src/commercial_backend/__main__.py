"""Days 061–063 additive local backend CLI. No HTTP server yet."""
from __future__ import annotations
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
ENV_REL=Path("data/processed/commercial/backend_env/local.env")

def init_env(root):
    dest=root/ENV_REL
    if not dest.resolve().is_relative_to(root):
        raise ValueError("unsafe_env_path")
    # Never create secrets in a tracked or non-ignored Git path.
    if (root/".git").exists():
        p=subprocess.run(["git","check-ignore","-q",str(ENV_REL)],cwd=root,capture_output=True)
        if p.returncode!=0:raise ValueError("local_env_path_not_gitignored")
        p=subprocess.run(["git","ls-files","--",str(ENV_REL)],cwd=root,capture_output=True)
        if p.returncode or p.stdout.strip():raise ValueError("local_env_tracked_or_git_error")
    dest.parent.mkdir(parents=True,exist_ok=True)
    payload=("LEGAL_BACKEND_MODE=research\nLEGAL_BACKEND_POSTGRES_HOST=127.0.0.1\n"
         "LEGAL_BACKEND_POSTGRES_PORT=55432\nLEGAL_BACKEND_POSTGRES_DB=legal_commercial_dev\n"
         "LEGAL_BACKEND_POSTGRES_USER=legal_backend\n"
         "LEGAL_BACKEND_POSTGRES_PASSWORD="+secrets.token_hex(32)+"\n"
         "LEGAL_BACKEND_REDIS_HOST=127.0.0.1\nLEGAL_BACKEND_REDIS_PORT=56379\n"
         "LEGAL_BACKEND_REDIS_PASSWORD="+secrets.token_hex(32)+"\nLEGAL_BACKEND_CONNECT_TIMEOUT=5\n")
    try:
        fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        if not dest.is_file():raise ValueError("invalid_existing_env")
        return {"status":"EXISTS_UNCHANGED","path":str(ENV_REL)}
    with os.fdopen(fd,"w",encoding="utf-8",newline="\n") as f:f.write(payload)
    return {"status":"CREATED_LOCAL_SECRETS","path":str(ENV_REL),"secrets_printed":False}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--env-file",type=Path)
    sub=p.add_subparsers(dest="command",required=True)
    for k in ("architecture-check","init-env","config-check","service-smoke","schema-ddl","schema-init","schema-check","schema-probe"):
        sub.add_parser(k)
    q=sub.add_parser("gate-summary");q.add_argument("--run-id",required=True)
    a=p.parse_args(argv);root=a.root.resolve()
    try:
        if a.command=="architecture-check":
            from .architecture import inventory
            r=inventory(root)
        elif a.command=="gate-summary":
            from .application import GateService
            from .legacy_adapter import LocalGateRepository
            r=asdict(GateService(LocalGateRepository(root)).get_review_state(a.run_id))
        elif a.command=="init-env":
            r=init_env(root)
        elif a.command=="schema-ddl":
            from .database import ddl
            print(ddl());return 0
        else:
            from .settings import load_settings
            s=load_settings(root,a.env_file)
            if a.command=="config-check":
                r=s.public()
            else:
                # Connections only for explicit live commands.
                from .database import postgres_engine,assert_db,init_schema,schema_state
                s.require_live()
                if a.command=="schema-init":
                    r=init_schema(s)
                else:
                    engine=postgres_engine(s)
                    try:
                        with engine.connect() as c:
                            assert_db(c,s)
                            if a.command=="service-smoke":
                                from sqlalchemy import text
                                import redis
                                db_ok=c.execute(text("SELECT 1")).scalar_one()==1
                                client=redis.Redis(host=s.redis_host,port=s.redis_port,password=s.redis_password.get_secret_value(),
                                                   socket_connect_timeout=s.connect_timeout,socket_timeout=s.connect_timeout)
                                try:redis_ok=bool(client.ping())
                                finally:client.close()
                                r={"postgres_ready":db_ok,"redis_ready":redis_ok,"profile":"local_development",
                                   "publication_allowed":False}
                            elif a.command=="schema-check":r=schema_state(c)
                            elif a.command=="schema-probe":
                                from .schema_probe import verify_constraints
                                if schema_state(c)["status"]!="STRUCTURE_MATCH":
                                    raise ValueError("initialize_matching_schema_first")
                                try:r=verify_constraints(c)|{"dialect":c.dialect.name,"rolled_back":True}
                                finally:c.rollback()
                    finally:engine.dispose()
        print(json.dumps(r,indent=2,ensure_ascii=True))
        if a.command=="architecture-check" and r["dependency_violations"]:return 2
        if a.command=="schema-check" and r["status"]!="STRUCTURE_MATCH":return 2
        return 0
    except Exception as exc:
        # Service exceptions and validation errors may contain credentials or values.
        print("BLOCKED / ERROR:",type(exc).__name__,file=sys.stderr)
        if a.command in {"service-smoke","schema-init","schema-check","schema-probe","config-check"}:
            print("Check the local profile, Docker health, dependencies, port conflicts and schema state.",file=sys.stderr)
        return 2
if __name__=="__main__":
    raise SystemExit(main())
