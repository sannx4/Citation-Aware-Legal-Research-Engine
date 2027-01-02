"""Operator-only import of explicit, release-bound precomputed vectors.
No model downloads or generated embeddings. Input file must stay under data/processed."""
from __future__ import annotations
import argparse,asyncio,json,hashlib
from pathlib import Path
from sqlalchemy import text
from .repositories import Scope
from .settings import load_settings
from .database import postgres_engine,assert_db
from .service_security import config,engine,transaction
from .vector_store import put,search
ROOT=Path(__file__).resolve().parents[2]

def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("action",choices=["import","search"]);a.add_argument("--root",type=Path,default=ROOT)
    a.add_argument("--tenant",default="local-legacy");a.add_argument("--dataset",required=True);a.add_argument("--release",required=True);a.add_argument("--model",required=True)
    a.add_argument("--dimension",type=int);a.add_argument("--input",type=Path,required=True);a.add_argument("--limit",type=int,default=10)
    args=a.parse_args(argv);db=None
    try:
        root=args.root.resolve();p=(root/args.input).resolve()
        if not p.is_relative_to((root/"data/processed").resolve()) or p.stat().st_size>32*1024*1024:raise ValueError("input_path_or_size")
        snapshot=p.read_bytes();digest=hashlib.sha256(snapshot).hexdigest();scope=Scope(args.tenant,args.dataset);settings=load_settings(root)
        if settings.mode!="research":raise ValueError("local_research_only")
        if args.action=="import":
            db=postgres_engine(settings);new=reused=0
            if args.dimension is None:raise ValueError("dimension_required")
            with db.begin() as c:
                assert_db(c,settings)
                for line in snapshot.splitlines():
                    if not line.strip():continue
                    r=json.loads(line)
                    if set(r)!={"document_id","version_id","chunk_id","text_sha256","embedding"}:raise ValueError("invalid_record")
                    fresh=put(c,scope,args.release,args.model,args.dimension,r["document_id"],r["version_id"],r["chunk_id"],r["text_sha256"],r["embedding"])
                    new+=int(fresh);reused+=int(not fresh)
                if not new+reused:raise ValueError("empty_input")
                if hashlib.sha256(p.read_bytes()).hexdigest()!=digest:raise ValueError("changed_input")
            result={"inserted":new,"unchanged":reused,"input_sha256":digest}
        else:
            q=json.loads(snapshot)
            async def run():
                eng=engine(settings,config(root))
                try:
                    async with transaction(eng,scope) as s:return await search(s,scope,args.release,args.model,q,args.limit)
                finally:await eng.dispose()
            result={"rows":asyncio.run(run(),loop_factory=asyncio.SelectorEventLoop)}
        print(json.dumps({**result,"publication_allowed":False},indent=2));return 0
    except Exception as e:
        print("VECTOR BLOCKED:",type(e).__name__);return 2
    finally:
        if db:db.dispose()
if __name__=="__main__":raise SystemExit(main())
