"""Day 065: scoped asynchronous repositories and immutable DTOs."""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol
from sqlalchemy import select, insert, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from . import models as m

@dataclass(frozen=True,slots=True)
class Scope:
    tenant_id:str
    dataset_id:str
    def __post_init__(self):
        if not all(isinstance(v,str) and v.strip() and len(v)<=320 for v in (self.tenant_id,self.dataset_id)):
            raise ValueError("invalid_scope")
    def values(self):return {"tenant_id":self.tenant_id,"dataset_id":self.dataset_id}

@dataclass(frozen=True,slots=True)
class DocumentRef:
    document_id:str
    version_id:str
    pdf_sha256:str
    title:str|None
    decision_precision:str
    review_state:str

@dataclass(frozen=True,slots=True)
class ChunkRef:
    chunk_id:str
    text_sha256:str
    text:str

@dataclass(frozen=True,slots=True)
class AuthorityRef:
    case_id:str
    name:str|None
    review_state:str

@dataclass(frozen=True,slots=True)
class ProvisionRef:
    statute_id:str
    provision_key:str
    version_id:str
    body_sha256:str
    review_state:str

@dataclass(frozen=True,slots=True)
class CitationObservation:
    document_id:str; version_id:str; mention_id:str; citation_text:str
    event_id:str; actor:str; treatment:str
    chunk_id:str|None=None

class LegalRepository(Protocol):
    async def documents(self,limit:int=50,after:tuple[str,str]|None=None)->tuple[DocumentRef,...]:...
    async def chunks(self,document_id:str,version_id:str,limit:int=50)->tuple[ChunkRef,...]:...
    async def authorities(self,limit:int=50)->tuple[AuthorityRef,...]:...
    async def provisions(self,statute_id:str,limit:int=50)->tuple[ProvisionRef,...]:...
    async def record_observation(self,observation:CitationObservation)->None:...

def bounded(n):
    if type(n) is not int or not 1<=n<=200:raise ValueError("limit_must_be_1_to_200")
    return n
def scoped(table,scope):
    return (table.c.tenant_id==scope.tenant_id,table.c.dataset_id==scope.dataset_id)

class AsyncLegalRepository:
    def __init__(self,session:AsyncSession,scope:Scope):
        self.session=session;self.scope=scope
    async def documents(self,limit=50,after=None):
        from sqlalchemy import and_, or_
        d=m.Document.__table__;v=m.DocumentVersion.__table__
        q=select(d.c.document_id,v.c.version_id,v.c.pdf_sha256,d.c.title,v.c.decision_precision,v.c.review_state).join(
            v,and_(d.c.tenant_id==v.c.tenant_id,d.c.dataset_id==v.c.dataset_id,d.c.document_id==v.c.document_id)).where(*scoped(d,self.scope))
        if after is not None:
            if len(after)!=2:raise ValueError("invalid_cursor")
            q=q.where(or_(d.c.document_id>after[0],and_(d.c.document_id==after[0],v.c.version_id>after[1])))
        r=await self.session.execute(q.order_by(d.c.document_id,v.c.version_id).limit(bounded(limit)))
        return tuple(DocumentRef(*row) for row in r)
    async def chunks(self,document_id,version_id,limit=50):
        c=m.Chunk.__table__
        q=select(c.c.chunk_id,c.c.text_sha256,c.c.chunk_text).where(*scoped(c,self.scope),c.c.document_id==document_id,c.c.version_id==version_id).order_by(c.c.chunk_id).limit(bounded(limit))
        return tuple(ChunkRef(*row) for row in await self.session.execute(q))
    async def authorities(self,limit=50):
        a=m.Authority.__table__
        q=select(a.c.case_id,a.c.canonical_name,a.c.review_state).where(*scoped(a,self.scope)).order_by(a.c.case_id).limit(bounded(limit))
        return tuple(AuthorityRef(*row) for row in await self.session.execute(q))
    async def provisions(self,statute_id,limit=50):
        v=m.ProvisionVersion.__table__
        q=select(v.c.statute_id,v.c.provision_key,v.c.version_id,v.c.body_sha256,v.c.review_state).where(*scoped(v,self.scope),v.c.statute_id==statute_id).order_by(v.c.provision_key,v.c.version_id).limit(bounded(limit))
        return tuple(ProvisionRef(*row) for row in await self.session.execute(q))
    async def record_observation(self,o):
        s=self.scope.values()
        values={**s,"document_id":o.document_id,"version_id":o.version_id,"mention_id":o.mention_id,"review_state":"NEEDS_REVIEW"}
        # Caller cannot supply target identity, judicial effect, or publication permission.
        await self.session.execute(insert(m.Citation).values(**values,citation_text=o.citation_text,chunk_id=o.chunk_id))
        await self.session.execute(insert(m.TreatmentEvent).values(**values,event_id=o.event_id,actor=o.actor,treatment=o.treatment))

def async_engine(settings,*,schema="public"):
    import re
    settings.require_live()
    if not re.fullmatch(r"public|lre_repo_test_[a-f0-9]{32}",schema):raise ValueError("invalid_schema")
    url=URL.create("postgresql+psycopg",username=settings.postgres_user,password=settings.postgres_password.get_secret_value(),
                   host=settings.postgres_host,port=settings.postgres_port,database=settings.postgres_db)
    return create_async_engine(url,pool_pre_ping=True,pool_size=3,max_overflow=0,pool_timeout=8,
        hide_parameters=True,connect_args={"connect_timeout":settings.connect_timeout,
        "options":f"-c statement_timeout=15000 -c lock_timeout=5000 -c search_path={schema},pg_catalog"})

async def complete_cleanup(coro):
    # A second cancellation must not strand a borrowed connection. Wait for close
    # before propagating cancellation; a cancelled commit's outcome is ambiguous.
    task=asyncio.ensure_future(coro)
    try:return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise

class AsyncUnitOfWork:
    def __init__(self,engine):
        self.engine=engine;self.factory=async_sessionmaker(engine,expire_on_commit=False)
    @asynccontextmanager
    async def transaction(self,scope:Scope,*,write=False):
        session=self.factory()
        try:
            await session.begin()
            if not write:await session.execute(text("SET TRANSACTION READ ONLY"))
            yield AsyncLegalRepository(session,scope)
            if write:await session.commit()
            else:await complete_cleanup(session.rollback())
        except BaseException:
            await complete_cleanup(session.rollback())
            raise
        finally:
            await complete_cleanup(session.close())
    async def close(self):await complete_cleanup(self.engine.dispose())

# Explicit CLI-only sync bridge. Never call from an event loop/request.
def documents_sync(settings,scope,limit=50):
    try:asyncio.get_running_loop()
    except RuntimeError:pass
    else:raise RuntimeError("sync_adapter_not_allowed_in_async_context")
    async def run():
        u=AsyncUnitOfWork(async_engine(settings))
        try:
            async with u.transaction(scope) as repo:return await repo.documents(limit)
        finally:await u.close()
    return asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
