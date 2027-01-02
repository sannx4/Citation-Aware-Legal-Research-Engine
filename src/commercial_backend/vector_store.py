"""Optional pgvector schema; exact cosine search, finite dimensions, release binding."""
import math, time, random
from sqlalchemy import text
from .repositories import Scope

def validate(values,dimension):
    if type(dimension)is not int or not 1<=dimension<=2048 or len(values)!=dimension:raise ValueError("dimension_mismatch")
    if any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e20 for x in values):raise ValueError("invalid_vector")
    if math.fsum(x*x for x in values)<=1e-30:raise ValueError("zero_vector")
    return "["+",".join(format(float(x),".9g") for x in values)+"]"

def install_vector(c):
    c.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    ns=c.execute(text("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector'")).scalar_one()
    if ns!="public":raise ValueError("vector_extension_schema_mismatch")
    c.exec_driver_sql("""CREATE TABLE IF NOT EXISTS commercial_service.embedding_model (
        tenant_id varchar(320) NOT NULL,dataset_id varchar(320) NOT NULL,
        release_id varchar(320) NOT NULL,model_id varchar(320) NOT NULL,dimension integer NOT NULL CHECK(dimension BETWEEN 1 AND 2048),
        PRIMARY KEY(tenant_id,dataset_id,release_id,model_id),
        UNIQUE(tenant_id,dataset_id,release_id,model_id,dimension),
        FOREIGN KEY(tenant_id,dataset_id) REFERENCES public.lre_dataset(tenant_id,dataset_id))""")
    c.exec_driver_sql("""CREATE TABLE IF NOT EXISTS commercial_service.embedding (
        tenant_id varchar(320) NOT NULL,dataset_id varchar(320) NOT NULL,
        release_id varchar(320) NOT NULL,model_id varchar(320) NOT NULL,dimension integer NOT NULL,
        document_id varchar(320) NOT NULL,version_id varchar(320) NOT NULL,chunk_id varchar(320) NOT NULL,
        text_sha256 varchar(64) NOT NULL CHECK(text_sha256 ~ '^[a-f0-9]{64}$'),
        value public.vector NOT NULL CHECK(public.vector_dims(value)=dimension),
        PRIMARY KEY(tenant_id,dataset_id,release_id,model_id,document_id,version_id,chunk_id),
        FOREIGN KEY(tenant_id,dataset_id,release_id,model_id,dimension) REFERENCES commercial_service.embedding_model(tenant_id,dataset_id,release_id,model_id,dimension),
        FOREIGN KEY(tenant_id,dataset_id,document_id,version_id,chunk_id) REFERENCES public.lre_chunk(tenant_id,dataset_id,document_id,version_id,chunk_id))""")
    for name in ("embedding_model","embedding"):
        t="commercial_service."+name
        c.exec_driver_sql(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        c.exec_driver_sql(f"DROP POLICY IF EXISTS vec_scope ON {t}")
        c.exec_driver_sql(f"CREATE POLICY vec_scope ON {t} FOR SELECT TO legal_research_api USING (tenant_id=nullif(current_setting('legal.tenant',true),'') AND dataset_id=nullif(current_setting('legal.dataset',true),''))")
        c.exec_driver_sql(f"REVOKE ALL ON {t} FROM PUBLIC,legal_research_api")
        c.exec_driver_sql(f"GRANT SELECT ON {t} TO legal_research_api")
    # PK prefix serves scoped exact queries. HNSW only benchmarked, not automatically enabled.

def register(c,scope,release,model,dimension):
    if type(dimension) is not int or not 1<=dimension<=2048:raise ValueError("dimension_mismatch")
    if not isinstance(model,str) or not model.strip() or len(model)>320:raise ValueError("invalid_model")
    # Candidate snapshots have no approved release ID: use immutable dataset ID only.
    expected=c.execute(text("SELECT coalesce(release_id,dataset_id) FROM public.lre_dataset WHERE tenant_id=:t AND dataset_id=:d"),{"t":scope.tenant_id,"d":scope.dataset_id}).scalar_one()
    if release!=expected:raise ValueError("release_mismatch")
    p={"t":scope.tenant_id,"d":scope.dataset_id,"r":release,"m":model,"n":dimension}
    c.execute(text("INSERT INTO commercial_service.embedding_model VALUES (:t,:d,:r,:m,:n) ON CONFLICT DO NOTHING"),p)
    if c.execute(text("SELECT dimension FROM commercial_service.embedding_model WHERE tenant_id=:t AND dataset_id=:d AND release_id=:r AND model_id=:m"),p).scalar_one()!=dimension:raise ValueError("model_dimension_conflict")

def put(c,scope,release,model,dimension,document,version,chunk,sha,values):
    register(c,scope,release,model,dimension)
    p={"t":scope.tenant_id,"d":scope.dataset_id,"r":release,"m":model,"n":dimension,"doc":document,"v":version,"ch":chunk,"h":sha,"value":validate(values,dimension)}
    result=c.execute(text("""INSERT INTO commercial_service.embedding
    SELECT tenant_id,dataset_id,cast(:r as varchar),cast(:m as varchar),:n,document_id,version_id,chunk_id,text_sha256,cast(:value as public.vector)
    FROM public.lre_chunk WHERE tenant_id=:t AND dataset_id=:d AND document_id=:doc AND version_id=:v AND chunk_id=:ch AND text_sha256=:h
    ON CONFLICT DO NOTHING"""),p)
    if not result.rowcount:
        equal=c.execute(text("""SELECT value=cast(:value as public.vector) AND text_sha256=:h FROM commercial_service.embedding
        WHERE tenant_id=:t AND dataset_id=:d AND release_id=:r AND model_id=:m AND document_id=:doc AND version_id=:v AND chunk_id=:ch"""),p).scalar()
        if not equal:raise ValueError("chunk_hash_or_immutable_vector_conflict")
    return bool(result.rowcount)

async def search(s,scope,release,model,values,k=10):
    if type(k)is not int or not 1<=k<=100:raise ValueError("invalid_k")
    p={"t":scope.tenant_id,"d":scope.dataset_id,"r":release,"m":model,"k":k}
    row=(await s.execute(text("""SELECT dimension FROM commercial_service.embedding_model m JOIN public.lre_dataset d USING(tenant_id,dataset_id)
     WHERE m.tenant_id=:t AND m.dataset_id=:d AND m.release_id=:r AND m.model_id=:m AND m.release_id=coalesce(d.release_id,d.dataset_id)"""),p)).scalar()
    if row is None:raise ValueError("unknown_model_release_or_scope")
    p["v"]=validate(values,row)
    return [dict(x) for x in (await s.execute(text("""SELECT document_id,version_id,chunk_id,
    1-(value OPERATOR(public.<=>) cast(:v as public.vector)) AS score FROM commercial_service.embedding
    WHERE tenant_id=:t AND dataset_id=:d AND release_id=:r AND model_id=:m
    ORDER BY value OPERATOR(public.<=>) cast(:v as public.vector),document_id,version_id,chunk_id LIMIT :k"""),p)).mappings()]

def benchmark(c,n=256,dim=8,k=10):
    if not 32<=n<=5000:raise ValueError("fixture_count_bounds")
    rng=random.Random(67071);vectors=[[rng.uniform(-1,1) for _ in range(dim)] for _ in range(n)]
    queries=[[rng.uniform(-1,1) for _ in range(dim)] for _ in range(8)]
    c.exec_driver_sql(f"CREATE TEMP TABLE vector_fixture (id integer PRIMARY KEY, v public.vector({dim})) ON COMMIT DROP")
    c.execute(text("INSERT INTO vector_fixture VALUES (:i,cast(:v as public.vector))"),[{"i":i,"v":validate(v,dim)} for i,v in enumerate(vectors)])
    def exact(v,q):return 1-math.fsum(a*b for a,b in zip(v,q))/math.sqrt(math.fsum(a*a for a in v)*math.fsum(b*b for b in q))
    def query(q):return list(c.execute(text("SELECT id FROM vector_fixture ORDER BY v OPERATOR(public.<=>) cast(:v as public.vector) LIMIT :k"),{"v":validate(q,dim),"k":k}).scalars())
    expected=[sorted(range(n),key=lambda i:exact(vectors[i],q))[:k] for q in queries]
    start=time.perf_counter();actual=[query(q) for q in queries]
    exact_ms=(time.perf_counter()-start)*1000/len(queries)
    if expected!=actual:raise ValueError("exact_parity_failed")
    faiss_status="OPTIONAL_FAISS_UNAVAILABLE"
    try:
        import faiss,numpy as np
        x=np.array(vectors,dtype="float32");qs=np.array(queries,dtype="float32")
        faiss.normalize_L2(x);faiss.normalize_L2(qs);ix=faiss.IndexFlatIP(dim);ix.add(x)
        ids=ix.search(qs,k)[1].tolist()
        if ids!=expected:raise ValueError("faiss_parity_failed")
        faiss_status="EXACT_PARITY"
    except ImportError:pass
    can_memory=c.execute(text("SELECT has_table_privilege(current_user,'pg_catalog.pg_backend_memory_contexts','SELECT')")).scalar_one()
    def memory():return int(c.execute(text("SELECT sum(total_bytes) FROM pg_catalog.pg_backend_memory_contexts")).scalar_one()) if can_memory else None
    before_memory=memory()
    start=time.perf_counter()
    c.exec_driver_sql("CREATE INDEX vector_fixture_hnsw ON vector_fixture USING hnsw (v public.vector_cosine_ops)")
    build_s=time.perf_counter()-start
    after_build_memory=memory()
    index_bytes=c.execute(text("SELECT pg_relation_size('vector_fixture_hnsw')")).scalar_one()
    c.exec_driver_sql("SET LOCAL enable_seqscan=off");c.exec_driver_sql("SET LOCAL hnsw.ef_search=40")
    plan=c.execute(text("EXPLAIN (FORMAT JSON) SELECT id FROM vector_fixture ORDER BY v OPERATOR(public.<=>) cast(:v as public.vector) LIMIT :k"),{"v":validate(queries[0],dim),"k":k}).scalar_one()
    start=time.perf_counter();ann=[query(q) for q in queries];ann_ms=(time.perf_counter()-start)*1000/len(queries)
    return {"fixture_count":n,"dimensions":dim,"queries":len(queries),"exact_top_k_parity":True,"faiss":faiss_status,
            "ann_recall_at_k":sum(len(set(a)&set(b)) for a,b in zip(ann,expected))/(len(queries)*k),
            "ann_index_disk_bytes":index_bytes,"ann_build_seconds":build_s,"exact_mean_ms":exact_ms,
            "ann_mean_ms":ann_ms,"ann_plan":plan,"backend_memory_context_bytes":{"before_build":before_memory,"after_build":after_build_memory,"after_queries":memory()},
            "memory_note":"Backend allocated memory context samples, not whole-server or peak build RAM. Index disk bytes measured separately.","synthetic":True}
