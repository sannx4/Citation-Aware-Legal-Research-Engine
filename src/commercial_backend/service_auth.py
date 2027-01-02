"""OIDC JWT validation using PyJWT and an explicitly trusted local JWKS export.
No automatic remote discovery, no custom token cryptography. Local-only fixture
issuer never used in commercial profile. Browser sessions are opaque and ephemeral."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime,timezone
import hashlib,json,secrets,time,threading
from pathlib import Path
import jwt
from sqlalchemy import text
from .repositories import Scope

AUTH_REL=Path("data/processed/commercial/backend_env/auth.local.json")
ROLES={"owner":{"read","annotate","admin"},"admin":{"read","annotate","admin"},"researcher":{"read","annotate"},"viewer":{"read"}}
class Denied(Exception):
    def __init__(self,status=401,code="authentication_required"):
        self.status=status;self.code=code
@dataclass(frozen=True)
class Identity:
    subject:str
    token_key:str
    expires:int
@dataclass(frozen=True)
class Principal:
    identity:Identity
    scope:Scope
    role:str
    def require(self,permission):
        if permission not in ROLES.get(self.role,set()):raise Denied(403,"forbidden")

def token_key(issuer,jti):
    return hashlib.sha256(json.dumps([issuer,jti],separators=(",",":")).encode()).hexdigest()

class Auth:
    def __init__(self,path:Path):
        self.path=path
    def read(self):
        try:
            cfg=json.loads(self.path.read_text(encoding="utf-8"))
            if cfg.get("profile")!="local_research" or not isinstance(cfg["jwks"]["keys"],list) or not cfg["issuer"] or not cfg["audience"]:raise ValueError()
            return cfg
        except Exception:raise Denied(503,"identity_configuration_unavailable") from None
    def validate(self,token):
        if not token or len(token)>16000:raise Denied()
        cfg=self.read()
        try:
            h=jwt.get_unverified_header(token)
            if h.get("alg")!="RS256" or not h.get("kid") or any(x in h for x in ("jku","jwk","x5u")):raise ValueError()
            matches=[x for x in cfg["jwks"]["keys"] if x.get("kid")==h["kid"] and x.get("kty")=="RSA" and x.get("use","sig")=="sig" and x.get("alg","RS256")=="RS256"]
            if len(matches)!=1:raise ValueError()
            key=jwt.PyJWK.from_dict(matches[0],algorithm="RS256").key
            if key.key_size<2048:raise ValueError()
            claims=jwt.decode(token,key,algorithms=["RS256"],issuer=cfg["issuer"],audience=cfg["audience"],options={"require":["iss","aud","sub","exp","iat","jti"]})
            now=int(time.time())
            if not all(isinstance(claims[x],str) and 0<len(claims[x])<=320 for x in ("sub","jti")):raise ValueError()
            if type(claims["iat"])is not int or type(claims["exp"])is not int or claims["exp"]-claims["iat"]>3600 or claims["iat"]>now or claims["exp"]<=now:raise ValueError()
            return Identity(claims["sub"],token_key(cfg["issuer"],claims["jti"]),claims["exp"])
        except (jwt.PyJWTError,ValueError,TypeError,KeyError,AttributeError):raise Denied() from None
    def principal(self,identity):
        # Server-controlled single workspace membership per principal, not claims/header.
        cfg=self.read()
        m=cfg.get("members",{}).get(identity.subject)
        if not m or m.get("role") not in ROLES or identity.expires<=time.time():raise Denied(403,"workspace_access_denied")
        try:return Principal(identity,Scope(m["tenant_id"],m["dataset_id"]),m["role"])
        except (ValueError,KeyError,TypeError):raise Denied(403,"workspace_access_denied") from None

async def not_revoked(session,identity):
    if identity.expires<=time.time():raise Denied()
    if (await session.execute(text("SELECT 1 FROM commercial_service.revoked_token WHERE token_key=:k"),{"k":identity.token_key})).first():raise Denied(401,"credential_revoked")

async def revoke(session,identity):
    await session.execute(text("INSERT INTO commercial_service.revoked_token VALUES (:k,:e) ON CONFLICT DO NOTHING"),{"k":identity.token_key,"e":datetime.fromtimestamp(identity.expires,timezone.utc)})

class Sessions:
    """One-worker local sessions. Restart invalidates all; no external token storage."""
    def __init__(self):self._data={};self._lock=threading.Lock()
    def start(self,identity):
        cookie=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
        with self._lock:
            self._data={k:v for k,v in self._data.items() if v[2]>time.time()}
            if len(self._data)>=256:raise Denied(429,"session_capacity")
            self._data[hashlib.sha256(cookie.encode()).digest()]=(identity,csrf,min(identity.expires,time.time()+900))
        return cookie,csrf
    def lookup(self,cookie,csrf=None,mutation=False):
        if not cookie or len(cookie)>200:raise Denied()
        with self._lock:entry=self._data.get(hashlib.sha256(cookie.encode()).digest())
        if not entry or entry[2]<=time.time():raise Denied()
        if mutation and not secrets.compare_digest(csrf or "",entry[1]):raise Denied(403,"csrf_denied")
        return entry[0]
    def end(self,cookie):
        with self._lock:self._data.pop(hashlib.sha256(cookie.encode()).digest(),None)
