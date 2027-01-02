"""Offline and explicit local PostgreSQL service acceptance tests."""
import asyncio,hashlib,importlib.util,io,json,os,tempfile,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
DEPS=all(importlib.util.find_spec(x) for x in ("fastapi","httpx","jwt","cryptography","alembic","sqlalchemy","psycopg","pydantic_settings"))
LIVE=DEPS and os.getenv("LEGAL_COMMERCIAL_LIVE_TESTS")=="1"
VECTOR=LIVE and os.getenv("LEGAL_COMMERCIAL_VECTOR_TESTS")=="1"
if DEPS:
    import jwt
    from fastapi.testclient import TestClient
    from cryptography.hazmat.primitives.asymmetric import rsa
    from sqlalchemy import text
    from src.commercial_backend import object_storage as O,service_auth as A,service_security as S,vector_store as V,api_contract as C
    from src.commercial_backend.repositories import Scope,AsyncLegalRepository
    from src.commercial_backend.database import postgres_engine
    from src.commercial_backend.settings import load_settings
    from src.commercial_backend.service_api import create_app,COOKIE,DocumentPage
ROOT=Path(__file__).resolve().parents[1]
PDF=b"%PDF-1.4\n% synthetic fixture\n%%EOF\n"
H=hashlib.sha256(PDF).hexdigest()

def auth_fixture(folder,scope,other=None):
    k=rsa.generate_private_key(public_exponent=65537,key_size=2048);kid="fixture-only"
    jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(k.public_key()));jwk.update(kid=kid,alg="RS256",use="sig")
    auth=folder/"auth.json";issuer="urn:fixture:"+uuid.uuid4().hex
    cfg={"profile":"local_research","issuer":issuer,"audience":"fixture-api","jwks":{"keys":[jwk]},
         "members":{"alice":{**scope.values(),"role":"viewer"}}}
    if other:cfg["members"]["bob"]={**other.values(),"role":"researcher"}
    auth.write_text(json.dumps(cfg),encoding="utf-8")
    def token(**over):
        now=int(time.time())
        claims={"iss":issuer,"aud":"fixture-api","sub":"alice","iat":now,"exp":now+300,"jti":uuid.uuid4().hex,**over}
        return jwt.encode(claims,k,algorithm="RS256",headers={"kid":kid})
    return A.Auth(auth),token,cfg

@unittest.skipUnless(DEPS,"optional service dependencies missing")
class OfflineTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
    def test_object_reuse_and_byte_identity(self):
        fixture=json.loads((ROOT/"tests/fixtures/commercial_067_071/byte_fixture.json").read_text())
        self.assertEqual(fixture["text"].encode(),PDF);self.assertEqual(fixture["sha256"],H)
        s=O.LocalStore(self.root);self.assertTrue(s.put(H,io.BytesIO(PDF)));self.assertFalse(s.put(H,io.BytesIO(PDF)))
        f,n=s.open_verified(H)
        with f:self.assertEqual(f.read(),PDF);self.assertEqual(n,len(PDF))
    def test_tampered_object(self):
        s=O.LocalStore(self.root);s.put(H,io.BytesIO(PDF));s.path(H).write_bytes(b"changed")
        with self.assertRaises(O.IntegrityError):s.open_verified(H)
        with self.assertRaises(O.IntegrityError):s.put(H,io.BytesIO(PDF))
    def test_traversal_and_size(self):
        for v in ("../"+"a"*64,"A"*64,"a"*63):
            with self.assertRaises(O.IntegrityError):O.key_for(v)
        with self.assertRaises(O.IntegrityError):O.verified_copy(io.BytesIO(PDF),H,limit=5)
    def test_non_pdf_and_wrong_hash(self):
        with self.assertRaises(O.IntegrityError):O.verified_copy(io.BytesIO(b"html"),hashlib.sha256(b"html").hexdigest())
        with self.assertRaises(O.IntegrityError):O.verified_copy(io.BytesIO(PDF),"0"*64)
    def test_s3_adapter_fake(self):
        class Fake:
            def put_object(self,**kw):self.data=kw["Body"].read();self.kw=kw
            def get_object(self,**kw):return {"Body":io.BytesIO(self.data)}
        f=Fake();s=O.S3Store(f,"fixture-bucket");self.assertTrue(s.put(H,io.BytesIO(PDF)));self.assertEqual(f.kw["IfNoneMatch"],"*")
        body,n=s.open_verified(H)
        with body:self.assertEqual(body.read(),PDF)
    def test_vector_validation(self):
        self.assertEqual(V.validate([1,0],2),"[1,0]")
        for values,d in [([1],2),([float("nan"),1],2),([0,0],2),([True,1],2),([1e30,1],2)]:
            with self.assertRaises(ValueError):V.validate(values,d)
    def test_token_claims_and_server_scope(self):
        a,t,c=auth_fixture(self.root,Scope("A","A-data"))
        identity=a.validate(t(tenant_id="evil",role="owner"))
        p=a.principal(identity);self.assertEqual(p.scope.tenant_id,"A");self.assertEqual(p.role,"viewer")
        with self.assertRaises(A.Denied):p.require("annotate")
        for claims in ({"aud":"wrong"},{"iss":"wrong"},{"exp":int(time.time())-1},{"iat":int(time.time())+100}):
            with self.assertRaises(A.Denied):a.validate(t(**claims))
        with self.assertRaises(A.Denied):a.validate(jwt.encode({"sub":"alice"},"x"*32,algorithm="HS256"))
        forged=t().split(".");forged[-1]=("B" if forged[-1][0]=="A" else "A")+forged[-1][1:]
        with self.assertRaises(A.Denied):a.validate(".".join(forged))
    def test_jwks_removal_and_membership_revocation(self):
        a,t,c=auth_fixture(self.root,Scope("A","A-data"));token=t();i=a.validate(token)
        c["members"]={};a.path.write_text(json.dumps(c))
        with self.assertRaises(A.Denied):a.principal(i)
        c["jwks"]["keys"]=[];a.path.write_text(json.dumps(c))
        with self.assertRaises(A.Denied):a.validate(token)
    def test_sessions_csrf_and_logout(self):
        a,t,c=auth_fixture(self.root,Scope("A","A-data"));i=a.validate(t());s=A.Sessions();cookie,csrf=s.start(i)
        self.assertEqual(s.lookup(cookie,csrf,True),i)
        for val in ("",csrf+"X"):
            with self.assertRaises(A.Denied):s.lookup(cookie,val,True)
        with self.assertRaises(A.Denied):s.lookup(cookie+"X")
        s.end(cookie)
        with self.assertRaises(A.Denied):s.lookup(cookie)
    def test_openapi_snapshot_and_generator(self):
        spec=C.snapshot();base=ROOT/"docs/commercial/api/v1"
        self.assertEqual(C.canonical(spec),(base/"openapi.json").read_text())
        self.assertEqual(C.generate(spec),(base/"client.generated.ts").read_text())
        self.assertIn("security",spec["paths"]["/v1/documents"]["get"])
        spec["components"]["schemas"]["DocumentItem"]["properties"]["title"]={"type":"integer"}
        self.assertNotEqual(C.generate(spec),(base/"client.generated.ts").read_text())
    def test_health_db_down_and_validation(self):
        a,t,c=auth_fixture(self.root,Scope("A","A-data"))
        app=create_app(runtime_factory=lambda:(None,a,O.LocalStore(self.root),"secret"*8))
        with TestClient(app,backend_options={"loop_factory":asyncio.SelectorEventLoop}) as cli:
            self.assertEqual(cli.get("/v1/health/live").status_code,200)
            self.assertEqual(cli.get("/v1/health/ready").status_code,503)
            response=cli.get("/v1/documents");self.assertEqual(response.status_code,401)
            self.assertEqual(response.json()["request_id"],response.headers["x-request-id"])
            self.assertEqual(cli.get("/not-found").status_code,404)
    def test_document_contract(self):
        p=DocumentPage.model_validate({"rows":[],"next_after":None,"publication_allowed":False})
        self.assertEqual(p.rows,[])
        with self.assertRaises(ValueError):DocumentPage.model_validate({"rows":[],"next_after":None,"publication_allowed":True})

@unittest.skipUnless(LIVE,"explicit local live tests opt-in")
class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings=load_settings(ROOT);cls.owner=postgres_engine(cls.settings);cls.cfg=S.config(ROOT)
        cls.tmp=tempfile.TemporaryDirectory();cls.folder=Path(cls.tmp.name)
        cls.a=Scope("fixture-"+uuid.uuid4().hex,"ds");cls.b=Scope("fixture-"+uuid.uuid4().hex,"ds")
        cls.auth,token,cfg=auth_fixture(cls.folder,cls.a,cls.b);cls.token=staticmethod(token)
        cls.store=O.LocalStore(cls.folder/"objects");cls.store.put(H,io.BytesIO(PDF))
        try:
            with cls.owner.begin() as c:
                S.audit(c)
                for scope,doc in ((cls.a,"doc-a"),(cls.b,"doc-b")):
                    p={"t":scope.tenant_id,"d":scope.dataset_id,"doc":doc,"h":H}
                    c.execute(text("INSERT INTO public.lre_tenant VALUES (:t,'synthetic')"),p)
                    c.execute(text("INSERT INTO public.lre_dataset(tenant_id,dataset_id,kind) VALUES(:t,:d,'SYNTHETIC')"),p)
                    c.execute(text("INSERT INTO public.lre_source(tenant_id,dataset_id,source_id) VALUES(:t,:d,'s')"),p)
                    c.execute(text("INSERT INTO public.lre_document(tenant_id,dataset_id,document_id,source_id,document_type,title) VALUES(:t,:d,:doc,'s','JUDGMENT','Synthetic fixture')"),p)
                    c.execute(text("INSERT INTO public.lre_document_version(tenant_id,dataset_id,document_id,version_id,pdf_sha256) VALUES(:t,:d,:doc,'v',:h)"),p)
                    c.execute(text("INSERT INTO commercial_service.object_version VALUES(:t,:d,:doc,'v',:h,:n,'PRIVATE_RESEARCH')"),p|{"n":len(PDF)})
                    c.execute(text("INSERT INTO public.lre_chunk(tenant_id,dataset_id,document_id,version_id,chunk_id,text_sha256,chunk_text) VALUES(:t,:d,:doc,'v','c',:h,'fixture')"),p)
        except BaseException:
            cls.tmp.cleanup();cls.owner.dispose();raise
        cls.revoked=[]
    @classmethod
    def tearDownClass(cls):
        with cls.owner.begin() as c:
            for scope in (cls.a,cls.b):
                p={"t":scope.tenant_id,"d":scope.dataset_id}
                if c.execute(text("SELECT to_regclass('commercial_service.embedding')")).scalar():
                    for table in ("commercial_service.embedding","commercial_service.embedding_model"):
                        c.execute(text(f"DELETE FROM {table} WHERE tenant_id=:t AND dataset_id=:d"),p)
                for table in ("commercial_service.object_version","public.lre_chunk","public.lre_document_version","public.lre_document","public.lre_source","public.lre_dataset"):
                    c.execute(text(f"DELETE FROM {table} WHERE tenant_id=:t AND dataset_id=:d"),p)
                c.execute(text("DELETE FROM public.lre_tenant WHERE tenant_id=:t"),p)
            for k in cls.revoked:c.execute(text("DELETE FROM commercial_service.revoked_token WHERE token_key=:k"),{"k":k})
        cls.owner.dispose();cls.tmp.cleanup()
    def client(self,https=False):
        return TestClient(create_app(runtime_factory=lambda:(S.engine(self.settings,self.cfg),self.auth,self.store,"fixture-ticket-secret-"*3)),
                          base_url="https://testserver" if https else "http://testserver",backend_options={"loop_factory":asyncio.SelectorEventLoop})
    def test_two_tenant_direct_rls_and_pool_reset(self):
        async def run():
            eng=S.engine(self.settings,self.cfg)
            try:
                async with S.transaction(eng,self.a) as s:
                    pid=(await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                    self.assertEqual((await s.execute(text("SELECT document_id FROM lre_document"))).scalars().all(),["doc-a"])
                    self.assertEqual((await s.execute(text("SELECT document_id FROM lre_document WHERE tenant_id=:t"),{"t":self.b.tenant_id})).all(),[])
                    self.assertEqual((await s.execute(text("SELECT document_id FROM commercial_service.object_version"))).scalars().all(),["doc-a"])
                async with S.transaction(eng) as s:
                    self.assertEqual((await s.execute(text("SELECT pg_backend_pid()"))).scalar_one(),pid)
                    self.assertEqual((await s.execute(text("SELECT document_id FROM lre_document"))).all(),[])
                async with S.transaction(eng,self.b) as s:self.assertEqual((await s.execute(text("SELECT document_id FROM lre_document"))).scalars().all(),["doc-b"])
                with self.assertRaises(Exception):
                    async with S.transaction(eng,self.a) as s:await s.execute(text("UPDATE lre_document SET title='unauthorized'"))
            finally:await eng.dispose()
        asyncio.run(run(),loop_factory=asyncio.SelectorEventLoop)
    def test_api_scope_ticket_download_and_error(self):
        with self.client() as c:
            h={"Authorization":"Bearer "+self.token()};b={"Authorization":"Bearer "+self.token(sub="bob")}
            self.assertEqual(c.get("/v1/health/ready").status_code,200)
            r=c.get("/v1/documents",headers=h);self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(DocumentPage.model_validate(r.json()).rows[0].document_id,"doc-a")
            self.assertEqual(c.get("/v1/documents",headers=b).json()["rows"][0]["document_id"],"doc-b")
            self.assertEqual(c.post("/v1/objects/ticket",headers=h,json={"document_id":"doc-b","version_id":"v"}).status_code,404)
            r=c.post("/v1/objects/ticket",headers=h,json={"document_id":"doc-a","version_id":"v"});self.assertEqual(r.status_code,200,r.text)
            ticket=r.json()["ticket"];rh={**h,"x-object-ticket":ticket}
            self.assertEqual(c.get("/v1/objects/download",headers=rh).content,PDF)
            self.assertEqual(c.get("/v1/objects/download",headers={**b,"x-object-ticket":ticket}).status_code,403)
            self.assertEqual(c.get("/v1/documents?limit=0",headers=h).status_code,422)
    def test_logout_revokes_and_csrf(self):
        token=self.token();self.revoked.append(self.auth.validate(token).token_key);h={"Authorization":"Bearer "+token}
        with self.client(https=True) as c:
            r=c.post("/v1/session",headers=h);self.assertEqual(r.status_code,200,r.text)
            self.assertIn("HttpOnly",r.headers["set-cookie"]);csrf=r.json()["csrf_token"]
            self.assertEqual(c.get("/v1/documents").status_code,200)
            self.assertEqual(c.post("/v1/logout").status_code,403)
            self.assertEqual(c.post("/v1/logout",headers={"x-csrf-token":csrf}).status_code,200)
            self.assertEqual(c.get("/v1/documents",headers=h).status_code,401)
    @unittest.skipUnless(VECTOR,"pgvector optional explicit live tests")
    def test_vector_repository_and_benchmark(self):
        with self.owner.begin() as c:
            self.assertTrue(V.put(c,self.a,"ds","fixture-model",2,"doc-a","v","c",H,[1,0]))
            self.assertFalse(V.put(c,self.a,"ds","fixture-model",2,"doc-a","v","c",H,[1,0]))
            V.put(c,self.b,"ds","fixture-model",2,"doc-b","v","c",H,[1,0])
            self.assertTrue(V.benchmark(c,64)["exact_top_k_parity"])
        async def run():
            eng=S.engine(self.settings,self.cfg)
            try:
                async with S.transaction(eng,self.a) as s:
                    self.assertEqual((await V.search(s,self.a,"ds","fixture-model",[1,0]))[0]["document_id"],"doc-a")
                    with self.assertRaises(ValueError):await V.search(s,self.b,"ds","fixture-model",[1,0])
                    with self.assertRaises(ValueError):await V.search(s,self.a,"wrong","fixture-model",[1,0])
                    with self.assertRaises(ValueError):await V.search(s,self.a,"ds","fixture-model",[1,0,0])
            finally:await eng.dispose()
        asyncio.run(run(),loop_factory=asyncio.SelectorEventLoop)
