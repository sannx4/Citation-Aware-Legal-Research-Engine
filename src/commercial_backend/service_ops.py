"""Explicit administration/serve/smoke CLI. Never prints secrets or tokens."""
from __future__ import annotations
import argparse,asyncio,json,hashlib,secrets,time,sys
from pathlib import Path
from datetime import datetime,timezone
from sqlalchemy import text
from .settings import load_settings
from .database import postgres_engine,assert_db
from .repositories import Scope
from .service_security import ensure_config,config,install,audit,private_json,ROLE
from .service_auth import AUTH_REL
from .object_storage import LocalStore
from .service_api import create_app,ROOT

TOKEN_REL=Path("data/processed/commercial/backend_env/smoke-token.local.json")

def archive(c,root,scope):
    """Link only exact previously projected, ledger-attested PDF input paths."""
    store=LocalStore(root/"data/processed/commercial/object_store")
    p={"t":scope.tenant_id,"d":scope.dataset_id}
    rows=c.execute(text("""SELECT i.path,i.file_sha256,i.byte_count FROM public.commercial_load_input i
     JOIN public.commercial_load_run r USING(run_id) WHERE r.tenant_id=:t AND r.dataset_id=:d AND i.path LIKE '%.pdf'"""),p).mappings().all()
    matches={r["file_sha256"]:r for r in rows}
    docs=c.execute(text("""SELECT v.document_id,v.version_id,v.pdf_sha256 FROM public.lre_document_version v
     JOIN public.lre_document d USING(tenant_id,dataset_id,document_id) JOIN public.lre_source s USING(tenant_id,dataset_id,source_id)
     WHERE v.tenant_id=:t AND v.dataset_id=:d AND s.access_scope<>'REVOKED'"""),p).mappings().all()
    reused=created=linked=0
    for d in docs:
        row=matches.get(d["pdf_sha256"])
        if row is None:raise ValueError("document_missing_frozen_pdf")
        rel=Path(row["path"])
        path=(root/rel).resolve()
        if rel.is_absolute() or not path.is_relative_to(root.resolve()) or not any(path.is_relative_to((root/f).resolve()) for f in ("data/raw/sample_cases","data/raw/statutes")):raise ValueError("archive_path_denied")
        if path.stat().st_size!=row["byte_count"]:raise ValueError("archive_size_mismatch")
        with path.open("rb") as f:added=store.put(d["pdf_sha256"],f)
        created+=int(added);reused+=int(not added)
        vals={**p,"doc":d["document_id"],"v":d["version_id"],"h":d["pdf_sha256"],"n":row["byte_count"]}
        c.execute(text("""INSERT INTO commercial_service.object_version VALUES(:t,:d,:doc,:v,:h,:n,'PRIVATE_RESEARCH') ON CONFLICT DO NOTHING"""),vals)
        if not c.execute(text("""SELECT 1 FROM commercial_service.object_version WHERE tenant_id=:t AND dataset_id=:d AND document_id=:doc AND version_id=:v AND pdf_sha256=:h AND byte_count=:n AND access_scope='PRIVATE_RESEARCH'"""),vals).first():raise ValueError("object_link_conflict")
        linked+=1
    if not linked:raise ValueError("empty_archive_scope")
    return {"linked_versions":linked,"new_objects":created,"reused_objects":reused,"publication_allowed":False}

def fixture_auth(root,scope):
    """Explicit local issuer one-shot; never creates a real production IdP."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    import jwt
    auth=root/AUTH_REL
    token=root/TOKEN_REL
    if auth.exists() or token.exists():raise ValueError("auth_files_exist_use_issue_or_manual_rotation")
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    from cryptography.hazmat.primitives import serialization
    pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    kid=secrets.token_hex(12);issuer="urn:legal-research:local-fixture:"+secrets.token_hex(12)
    jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()));jwk.update(kid=kid,alg="RS256",use="sig")
    private_json(auth,{"profile":"local_research","issuer":issuer,"audience":"lre-local-api","jwks":{"keys":[jwk]},"members":{"local-demo":{"tenant_id":scope.tenant_id,"dataset_id":scope.dataset_id,"role":"viewer"}},"fixture_issuer":True})
    private_json(root/"data/processed/commercial/backend_env/fixture-signing.local.json",{"pem":pem,"kid":kid,"issuer":issuer})
    issue(root)
    return {"status":"LOCAL_FIXTURE_ISSUER_CREATED","publication_allowed":False,"token_written_private_file":True}

def issue(root):
    import jwt,os
    p=root/"data/processed/commercial/backend_env/fixture-signing.local.json"
    x=json.loads(p.read_text(encoding="utf-8"));a=json.loads((root/AUTH_REL).read_text(encoding="utf-8"))
    if not a.get("fixture_issuer") or x["issuer"]!=a["issuer"]:raise ValueError("fixture_issuer_only")
    now=int(time.time());token=jwt.encode({"iss":x["issuer"],"aud":a["audience"],"sub":"local-demo","iat":now,"exp":now+900,"jti":secrets.token_hex(20)},x["pem"],algorithm="RS256",headers={"kid":x["kid"]})
    dest=root/TOKEN_REL;tmp=dest.with_name(dest.name+"."+secrets.token_hex(6))
    private_json(tmp,{"token":token});os.replace(tmp,dest)
    return {"status":"LOCAL_SMOKE_TOKEN_WRITTEN","expires_in":900}

def smoke(root,port):
    import httpx
    token=json.loads((root/TOKEN_REL).read_text(encoding="utf-8"))["token"]
    with httpx.Client(base_url=f"http://127.0.0.1:{port}",timeout=30,trust_env=False) as cli:
        assert cli.get("/v1/health/live").status_code==200
        assert cli.get("/v1/health/ready").status_code==200
        assert cli.get("/v1/documents").status_code==401
        h={"Authorization":"Bearer "+token};r=cli.get("/v1/documents?limit=2",headers=h);r.raise_for_status();body=r.json()
        first=body["rows"][0]
        r=cli.post("/v1/objects/ticket",headers=h,json={"document_id":first["document_id"],"version_id":first["version_id"]});r.raise_for_status()
        result=cli.get("/v1/objects/download",headers={**h,"x-object-ticket":r.json()["ticket"]});result.raise_for_status()
        assert hashlib.sha256(result.content).hexdigest()==first["pdf_sha256"]
        invalid=cli.get("/v1/documents?limit=0",headers=h);assert invalid.status_code==422 and "request_id" in invalid.json()
        return {"status":"SMOKE_PASS","documents_returned":len(body["rows"]),"pdf_hash_verified":True,"anonymous_denied":True,"error_contract":True,"publication_allowed":False}

def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("command",choices=["init","check","archive","auth-fixture","issue-token","serve","smoke","vector-benchmark"])
    a.add_argument("--root",type=Path,default=ROOT);a.add_argument("--env-file",type=Path);a.add_argument("--vector",action="store_true")
    a.add_argument("--tenant",default="local-legacy");a.add_argument("--dataset");a.add_argument("--port",type=int,default=58069)
    args=a.parse_args(argv);root=args.root.resolve();eng=None
    try:
        if not 1024<=args.port<=65535:raise ValueError("port")
        s=load_settings(root,args.env_file)
        if s.mode!="research":raise ValueError("local_research_only")
        if args.command=="serve":
            import uvicorn
            if args.env_file:raise ValueError("serve_requires_default_local_env")
            # Explicit SelectorEventLoop for psycopg on Windows. One local worker.
            server=uvicorn.Server(uvicorn.Config(create_app(root),host="127.0.0.1",port=args.port,workers=1,access_log=False,proxy_headers=False,log_level="warning"))
            asyncio.run(server.serve(),loop_factory=asyncio.SelectorEventLoop);return 0
        if args.command=="smoke":r=smoke(root,args.port)
        elif args.command=="issue-token":r=issue(root)
        elif args.command=="auth-fixture":
            scope=Scope(args.tenant,args.dataset)
            eng=postgres_engine(s)
            with eng.connect() as c:
                assert_db(c,s)
                if not c.execute(text("SELECT 1 FROM public.lre_dataset WHERE tenant_id=:t AND dataset_id=:d"),{"t":scope.tenant_id,"d":scope.dataset_id}).first():raise ValueError("unknown_dataset")
            r=fixture_auth(root,scope)
        else:
            eng=postgres_engine(s)
            with eng.begin() as c:
                assert_db(c,s)
                if args.command=="init":r=install(c,ensure_config(root)["password"],vector=args.vector)
                elif args.command=="check":r=audit(c)
                elif args.command=="archive":r=archive(c,root,Scope(args.tenant,args.dataset))
                elif args.command=="vector-benchmark":
                    from .vector_store import benchmark
                    r=benchmark(c)
        print(json.dumps(r,indent=2,default=str));return 0
    except Exception as exc:
        # Never expose SQL parameters, raw tokens or source text.
        print("SERVICE BLOCKED:",type(exc).__name__,"; check runbook and local inputs",file=sys.stderr);return 2
    finally:
        if eng:eng.dispose()
if __name__=="__main__":raise SystemExit(main())
