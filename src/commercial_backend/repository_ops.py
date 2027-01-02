"""Explicit local scoped queries and sanitized EXPLAIN sample."""
import argparse,json,sys
from dataclasses import asdict
from pathlib import Path
from sqlalchemy import text
from .settings import load_settings
from .database import postgres_engine,assert_db
from .repositories import Scope,documents_sync

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["documents","plan"])
    p.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[2])
    p.add_argument("--tenant",default="local-legacy");p.add_argument("--dataset",required=True)
    p.add_argument("--limit",type=int,default=20)
    a=p.parse_args(argv)
    eng=None
    try:
        s=load_settings(a.root.resolve());scope=Scope(a.tenant,a.dataset)
        if a.command=="documents":
            rows=documents_sync(s,scope,a.limit)
            r={"rows":[asdict(x) for x in rows],"publication_allowed":False}
        else:
            eng=postgres_engine(s)
            with eng.connect() as c:
                assert_db(c,s)
                plan=c.execute(text("""EXPLAIN (FORMAT JSON, COSTS FALSE) SELECT d.document_id,v.version_id,v.pdf_sha256
                    FROM lre_document d JOIN lre_document_version v USING (tenant_id,dataset_id,document_id)
                    WHERE d.tenant_id=:t AND d.dataset_id=:d ORDER BY d.document_id,v.version_id LIMIT 20"""),
                    {"t":scope.tenant_id,"d":scope.dataset_id}).scalar_one()
            # Plan is local evidence, cannot establish actual production performance.
            r={"plan":plan,"note":"EXPLAIN only; not a production benchmark","publication_allowed":False}
        print(json.dumps(r,indent=2,ensure_ascii=True));return 0
    except Exception as e:print("REPOSITORY BLOCKED:",type(e).__name__,file=sys.stderr);return 2
    finally:
        if eng is not None:eng.dispose()
if __name__=="__main__":raise SystemExit(main())
