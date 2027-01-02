"""Versioned, local-only FastAPI contract; all legal content is private candidates."""
from __future__ import annotations
import asyncio, secrets, time, uuid
from contextlib import asynccontextmanager
from pathlib import Path
from dataclasses import asdict
from typing import Literal
import jwt
from fastapi import FastAPI,Request,Depends,Query,Cookie
from fastapi.responses import JSONResponse,StreamingResponse
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPBearer, APIKeyCookie
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel,Field
from sqlalchemy import text
from .service_security import config,engine,transaction
from .service_auth import Auth,AUTH_REL,Denied,Sessions,not_revoked,revoke
from .object_storage import LocalStore,IntegrityError,BLOCK
from .repositories import AsyncLegalRepository
from .settings import load_settings

ROOT=Path(__file__).resolve().parents[2]
COOKIE="__Host-lre_session"
class ErrorBody(BaseModel):
    code:str
    request_id:str
class Health(BaseModel):
    status:Literal["live","ready"]
    publication_allowed:Literal[False]=False
class DocumentItem(BaseModel):
    document_id:str
    version_id:str
    pdf_sha256:str
    title:str|None
    decision_precision:str
    review_state:str
class DocumentPage(BaseModel):
    rows:list[DocumentItem]
    next_after:list[str]|None
    publication_allowed:Literal[False]=False
class TicketRequest(BaseModel):
    document_id:str=Field(min_length=1,max_length=320)
    version_id:str=Field(min_length=1,max_length=320)
class TicketResponse(BaseModel):
    ticket:str
    expires_in:int
class SessionResponse(BaseModel):
    csrf_token:str
class LogoutResponse(BaseModel):
    status:Literal["revoked"]
ERRORS={401:{"model":ErrorBody},403:{"model":ErrorBody},404:{"model":ErrorBody},422:{"model":ErrorBody},503:{"model":ErrorBody}}
def create_app(root:Path=ROOT,*,runtime_factory=None):
    @asynccontextmanager
    async def lifespan(app):
        # Engine construction performs no DB requests; configuration is explicit.
        if runtime_factory: app.state.runtime=runtime_factory()
        else:
            cfg=config(root);s=load_settings(root)
            if not isinstance(cfg.get("ticket_secret"),str) or len(cfg["ticket_secret"])<32:raise ValueError("ticket_secret_required")
            app.state.runtime=(engine(s,cfg),Auth(root/AUTH_REL),LocalStore(root/"data/processed/commercial/object_store"),cfg["ticket_secret"])
        app.state.sessions=Sessions()
        try:yield
        finally:
            if app.state.runtime[0] is not None:await app.state.runtime[0].dispose()
    app=FastAPI(title="Legal Research Engine Local API",version="1.0.0",lifespan=lifespan,docs_url="/docs",redoc_url=None)
    @app.middleware("http")
    async def correlation(request,call_next):
        request.state.request_id=uuid.uuid4().hex
        try:response=await call_next(request)
        except Exception:response=error(request,503,"service_unavailable")
        response.headers["X-Request-ID"]=request.state.request_id
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response
    def error(request,status,code):return JSONResponse(status_code=status,content={"code":code,"request_id":request.state.request_id})
    @app.exception_handler(Denied)
    async def denied(request,exc):return error(request,exc.status,exc.code)
    @app.exception_handler(RequestValidationError)
    async def invalid(request,exc):return error(request,422,"invalid_request")
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request,exc):return error(request,exc.status_code,"http_error")
    def runtime(request):return request.app.state.runtime
    async def identity(request:Request, _bearer=Depends(HTTPBearer(auto_error=False)), _session=Depends(APIKeyCookie(name=COOKIE,auto_error=False))):
        eng,auth,_,_=runtime(request)
        raw=request.headers.get("authorization")
        cookie=request.cookies.get(COOKIE)
        if raw and cookie:raise Denied(400,"ambiguous_credentials")
        if raw:
            if not raw.startswith("Bearer "):raise Denied()
            ident=auth.validate(raw[7:])
        elif cookie:
            ident=request.app.state.sessions.lookup(cookie,request.headers.get("x-csrf-token"),request.method not in {"GET","HEAD","OPTIONS"})
        else:raise Denied()
        async with transaction(eng) as s:await not_revoked(s,ident)
        return ident
    async def principal(request:Request,ident=Depends(identity)):
        p=runtime(request)[1].principal(ident);p.require("read");return p
    @app.get("/v1/health/live",response_model=Health)
    async def live():return {"status":"live"}
    @app.get("/v1/health/ready",response_model=Health,responses={503:{"model":ErrorBody}})
    async def ready(request:Request):
        eng,auth,_,_=runtime(request)
        auth.read()
        async with transaction(eng) as s:
            ok=(await s.execute(text("SELECT to_regclass('commercial_service.object_version') IS NOT NULL AND to_regclass('commercial_service.revoked_token') IS NOT NULL"))).scalar()
            if not ok:raise Denied(503,"schema_unavailable")
        return {"status":"ready"}
    @app.get("/v1/documents",response_model=DocumentPage,responses=ERRORS)
    async def documents(request:Request,limit:int=Query(25,ge=1,le=199),after_document:str|None=Query(None,max_length=320),after_version:str|None=Query(None,max_length=320),p=Depends(principal)):
        if (after_document is None)!=(after_version is None):raise Denied(422,"invalid_cursor")
        async with transaction(runtime(request)[0],p.scope) as s:
            rows=await AsyncLegalRepository(s,p.scope).documents(limit+1,(after_document,after_version) if after_document is not None else None)
        page=rows[:limit]
        return {"rows":[asdict(r) for r in page],"next_after":[page[-1].document_id,page[-1].version_id] if len(rows)>limit else None}
    async def object_meta(s,p,doc,ver):
        # Both RLS and explicit keys; private access only, no public route.
        row=(await s.execute(text("""SELECT o.pdf_sha256,o.byte_count FROM commercial_service.object_version o
        JOIN public.lre_document_version v USING(tenant_id,dataset_id,document_id,version_id)
        JOIN public.lre_document d USING(tenant_id,dataset_id,document_id)
        JOIN public.lre_source src USING(tenant_id,dataset_id,source_id)
        WHERE o.tenant_id=:t AND o.dataset_id=:d AND o.document_id=:doc AND o.version_id=:v
        AND o.pdf_sha256=v.pdf_sha256 AND o.access_scope='PRIVATE_RESEARCH' AND src.access_scope<>'REVOKED'"""),
        {"t":p.scope.tenant_id,"d":p.scope.dataset_id,"doc":doc,"v":ver})).first()
        if not row:raise Denied(404,"object_not_available")
        return row
    @app.post("/v1/objects/ticket",response_model=TicketResponse,responses=ERRORS)
    async def make_ticket(request:Request,body:TicketRequest,p=Depends(principal)):
        eng,_,_,secret=runtime(request)
        async with transaction(eng,p.scope) as s:await object_meta(s,p,body.document_id,body.version_id)
        now=int(time.time());exp=min(now+60,p.identity.expires)
        payload={"iss":"lre-local-object","aud":"lre-download","sub":p.identity.subject,"jti":secrets.token_urlsafe(16),
                 "iat":now,"exp":exp,"tk":p.identity.token_key,"t":p.scope.tenant_id,"d":p.scope.dataset_id,"doc":body.document_id,"v":body.version_id}
        return {"ticket":jwt.encode(payload,secret,algorithm="HS256"),"expires_in":exp-now}
    @app.get("/v1/objects/download",responses={200:{"content":{"application/pdf":{}}},**ERRORS},response_class=StreamingResponse)
    async def download(request:Request,p=Depends(principal)):
        eng,_,store,secret=runtime(request)
        # Ticket passed by header, not URL/logs; bearer or authenticated browser session required again.
        try:
            raw=request.headers.get("x-object-ticket","")
            if len(raw)>16000:raise ValueError()
            t=jwt.decode(raw,secret,algorithms=["HS256"],issuer="lre-local-object",audience="lre-download",options={"require":["exp","iat","jti","sub"]})
            if (t["sub"],t["tk"],t["t"],t["d"])!=(p.identity.subject,p.identity.token_key,p.scope.tenant_id,p.scope.dataset_id):raise ValueError()
            doc,ver=t["doc"],t["v"]
        except (jwt.PyJWTError,ValueError,KeyError,TypeError):raise Denied(403,"object_ticket_denied") from None
        async with transaction(eng,p.scope) as s:meta=await object_meta(s,p,doc,ver)
        try:spool,n=await asyncio.to_thread(store.open_verified,meta[0])
        except (OSError,IntegrityError):raise Denied(404,"object_not_available") from None
        if n!=meta[1]:spool.close();raise Denied(404,"object_not_available")
        def stream():
            with spool:
                while b:=spool.read(BLOCK):yield b
        return StreamingResponse(stream(),media_type="application/pdf",headers={"Content-Length":str(n),"Content-Disposition":'attachment; filename="document.pdf"'})
    @app.post("/v1/session",response_model=SessionResponse,responses=ERRORS)
    async def session(request:Request,ident=Depends(identity)):
        # Issued through bearer exchange from trusted backend over HTTPS, no browser storage.
        if not request.headers.get("authorization") or request.url.scheme!="https":raise Denied(403,"https_bearer_exchange_required")
        runtime(request)[1].principal(ident)
        cookie,csrf=request.app.state.sessions.start(ident)
        resp=JSONResponse({"csrf_token":csrf})
        resp.set_cookie(COOKIE,cookie,max_age=min(900,max(0,ident.expires-int(time.time()))),httponly=True,secure=True,samesite="strict",path="/")
        return resp
    @app.post("/v1/logout",response_model=LogoutResponse,responses=ERRORS)
    async def logout(request:Request,ident=Depends(identity)):
        async with transaction(runtime(request)[0]) as s:await revoke(s,ident)
        if cookie:=request.cookies.get(COOKIE):request.app.state.sessions.end(cookie)
        resp=JSONResponse({"status":"revoked"});resp.delete_cookie(COOKIE,path="/",secure=True,httponly=True,samesite="strict")
        return resp
    return app
