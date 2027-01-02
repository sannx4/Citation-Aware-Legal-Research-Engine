"""Day 064-066 tests. Live checks require explicit opt-in and isolated schemas."""
from __future__ import annotations
import asyncio,importlib.util,json,os,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch

DEPS=all(importlib.util.find_spec(x) for x in ("alembic","sqlalchemy","psycopg","pydantic_settings"))
LIVE=DEPS and os.environ.get("LEGAL_COMMERCIAL_LIVE_TESTS")=="1"
if DEPS:
    from sqlalchemy import text,select,insert,event
    from src.commercial_backend import legacy_loader as L, migration_ops as M, repositories as R, models as m
    from src.commercial_backend.settings import load_settings
    from src.commercial_backend.database import postgres_engine
    fp=Path(__file__).parent/"fixtures/commercial_064_066/snapshot_fixture.py"
    spec=importlib.util.spec_from_file_location("fixture064",fp);fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)

@unittest.skipUnless(DEPS,"optional Day 064 backend dependencies missing")
class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name);fixture.make(self.root)
    def plan(self):return L.prepare(self.root)
    def test_frozen_baseline(self):
        self.assertEqual(len(M.expected_names("baseline")),18)
        self.assertEqual(M.expected_names("baseline"),set(m.Base.metadata.tables))
        self.assertEqual(len(M.expected_names("intake")),3)
    def test_migration_chain(self):
        from alembic.script import ScriptDirectory
        from alembic.config import Config
        c=Config();c.set_main_option("script_location",str(M.MIGRATIONS))
        s=ScriptDirectory.from_config(c)
        self.assertEqual(s.get_current_head(),M.HEAD)
        self.assertEqual(s.get_revision(M.HEAD).down_revision,"064_baseline")
    def test_duplicate_and_quarantine(self):
        p=self.plan();r=L.counts(p)
        self.assertEqual(r["by_disposition"]["DUPLICATE"],1)
        self.assertEqual(r["quarantine_reasons"]["conflicting_duplicate_id"],2)
        self.assertEqual(r["quarantine_reasons"]["malformed_json"],1)
        self.assertEqual(len(p.tables["lre_chunk"]),1)
    def test_hierarchy_topological(self):
        p=self.plan()
        self.assertEqual([x["provision_key"] for x in p.tables["lre_provision"]],["P1","P2"])
        self.assertEqual(L.counts(p)["quarantine_reasons"]["missing_or_cyclic_parent"],1)
    def test_reported_review_not_authentication(self):
        p=self.plan()
        self.assertEqual(p.tables["lre_authority"][0]["review_state"],"NEEDS_REVIEW")
        r=next(r for r in p.s.rows if r.kind=="authorities")
        self.assertEqual(r.db("fixture")["reported_review_state"],"REVIEWER_ATTESTED")
        self.assertNotIn("target_case_id",p.tables["lre_citation"][0])
        self.assertNotIn("legal_effect",p.tables["lre_treatment_event"][0])
    def test_dates_unknown(self):
        p=self.plan()
        self.assertTrue(all("decision_lower" not in x for x in p.tables["lre_document_version"]))
    def test_snapshot_repeat(self):
        p=self.plan();p2=self.plan()
        self.assertEqual(p.s.fingerprint(),p2.s.fingerprint());self.assertEqual(p.tables,p2.tables)
    def test_source_change_detected(self):
        p=self.plan();(self.root/"data/raw/sample_cases/FICT_A.pdf").write_bytes(b"changed")
        with self.assertRaises(ValueError):p.s.verify()
        plan2=self.plan();self.assertNotIn("FICT_A",plan2.documents)
    def test_unsafe_pdf_filename(self):
        s=L.Snapshot(self.root)
        with self.assertRaises(ValueError):s.pdf("../outside.pdf","data/raw/sample_cases","a"*64)
    def test_malformed_and_nonfinite(self):
        with self.assertRaises(ValueError):L.parse_json('{"x": 1, "x": 2}')
        with self.assertRaises(ValueError):L.parse_json('{"x": NaN}')
    def test_no_external_input(self):
        with self.assertRaises(ValueError):L.safe_path(self.root,Path(__file__))
    def test_stale_gate_fails_closed(self):
        gate_id="a"*32
        folder=self.root/"data/processed/commercial/phase2_gate"/gate_id;folder.mkdir(parents=True)
        (folder/"report.json").write_text(json.dumps({"status":"BLOCKED_PHASE2_RELEASE","publication_allowed":False}))
        (folder/"input_hashes_after.json").write_text(json.dumps({"data/processed/legal_chunks.jsonl":{"exists":True,"sha256":"0"*64}}))
        with self.assertRaisesRegex(ValueError,"gate_inputs_changed"):L.prepare(self.root,gate_id)
    def test_scope_bounds(self):
        with self.assertRaises(ValueError):R.Scope("","D")
        with self.assertRaises(ValueError):R.bounded(201)
    def test_sync_bridge_rejects_running_loop(self):
        async def run():
            with self.assertRaises(RuntimeError):R.documents_sync(None,R.Scope("T","D"))
        asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)

@unittest.skipUnless(LIVE,"opt-in PostgreSQL integration; set LEGAL_COMMERCIAL_LIVE_TESTS=1")
class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings=load_settings(Path(__file__).resolve().parents[1])
        cls.engine=postgres_engine(cls.settings)
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()
    def schema(self):
        s="lre_repo_test_"+uuid.uuid4().hex
        with self.engine.begin() as c:c.exec_driver_sql("CREATE SCHEMA "+M.quote_schema(s))
        def cleanup():
            with self.engine.begin() as c:c.exec_driver_sql("DROP SCHEMA "+M.quote_schema(s)+" CASCADE")
        self.addCleanup(cleanup);return s
    def migrated(self):
        s=self.schema()
        with self.engine.begin() as c:M.migration(c,schema=s)
        return s
    def test_fresh_equals_existing_adoption(self):
        a=self.schema();b=self.schema()
        with self.engine.begin() as c:
            M.set_schema(c,b);M.execute_ddl(c,M.load_statements("baseline"))
            c.exec_driver_sql("INSERT INTO lre_tenant VALUES ('FIXTURE_KEEP','Fixture')")
        with self.engine.begin() as c:r1=M.migration(c,schema=a)
        with self.engine.begin() as c:
            r2=M.migration(c,schema=b)
            self.assertEqual(c.execute(text("SELECT label FROM lre_tenant WHERE tenant_id='FIXTURE_KEEP'")).scalar_one(),"Fixture")
        self.assertEqual(r1["schema_checksums"],r2["schema_checksums"])
        with self.engine.begin() as c:self.assertEqual(M.migration(c,"check",schema=b)["revision"],M.HEAD)
    def test_drift_fails_without_stamp(self):
        s=self.schema()
        with self.engine.begin() as c:
            M.set_schema(c,s);M.execute_ddl(c,M.load_statements("baseline"));c.exec_driver_sql("ALTER TABLE lre_tenant ADD COLUMN drift text")
        with self.assertRaises(ValueError):
            with self.engine.begin() as c:M.migration(c,schema=s)
        with self.engine.begin() as c:
            M.set_schema(c,s);self.assertIsNone(M.current(c,s))
            self.assertFalse("commercial_load_run" in M.table_names(c,s))
    def test_mid_revision_failure_rolls_back(self):
        s=self.schema();original=M.execute_ddl
        def bad(c,statements):
            if any("CREATE TABLE commercial_load_run" in x for x in statements):
                c.exec_driver_sql(statements[0]);raise RuntimeError("fixture injection")
            return original(c,statements)
        with self.assertRaises(RuntimeError):
            with self.engine.begin() as c:
                with patch.object(M,"execute_ddl",side_effect=bad):M.migration(c,schema=s)
        with self.engine.begin() as c:self.assertEqual(M.table_names(c,s),set())
    def test_loader_atomic_restart(self):
        s=self.migrated()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);fixture.make(root);p=L.prepare(root)
            with self.assertRaises(RuntimeError):
                with self.engine.begin() as c:M.set_schema(c,s);L.persist(c,p,inject_failure=True)
            with self.engine.begin() as c:
                M.set_schema(c,s)
                self.assertEqual(c.execute(text("SELECT count(*) FROM commercial_load_run")).scalar_one(),0)
                self.assertEqual(c.execute(text("SELECT count(*) FROM lre_document")).scalar_one(),0)
            with self.engine.begin() as c:M.set_schema(c,s);r=L.persist(c,p)
            with self.engine.begin() as c:
                M.set_schema(c,s);r2=L.persist(c,L.prepare(root))
                self.assertEqual(r2["status"],"UNCHANGED");self.assertEqual(r["run_id"],r2["run_id"])
                self.assertEqual(c.execute(text("SELECT count(*) FROM lre_citation WHERE target_case_id IS NOT NULL")).scalar_one(),0)
            p.s.verify()
    def test_async_commit_rollback_cancel_bounded_and_pool(self):
        s=self.migrated();scope=R.Scope("FIXTURE_T","FIXTURE_D")
        with self.engine.begin() as c:
            M.set_schema(c,s);c.execute(insert(m.Tenant).values(tenant_id=scope.tenant_id,label="Fixture"))
            c.execute(insert(m.Dataset).values(**scope.values(),kind="SYNTHETIC"))
            c.execute(insert(m.Source).values(**scope.values(),source_id="S"))
            c.execute(insert(m.Document).values(**scope.values(),document_id="D",source_id="S",document_type="JUDGMENT"))
            c.execute(insert(m.DocumentVersion).values(**scope.values(),document_id="D",version_id="V",pdf_sha256="a"*64))
        async def run():
            from sqlalchemy.exc import IntegrityError
            engine=R.async_engine(self.settings,schema=s);u=R.AsyncUnitOfWork(engine)
            sql=[]
            def track(conn,cursor,statement,parameters,context,executemany):sql.append(statement)
            event.listen(engine.sync_engine,"before_cursor_execute",track)
            def obs(i,actor="COURT"):return R.CitationObservation("D","V","M"+i,"Fixture","E"+i,actor,"REFERRED_TO")
            try:
                async with u.transaction(scope) as repo:
                    n=len(sql);result=await repo.documents(5);self.assertEqual(len(sql)-n,1);self.assertEqual(result[0].pdf_sha256,"a"*64)
                async with u.transaction(R.Scope("OTHER","FIXTURE_D")) as repo:self.assertEqual(await repo.documents(),())
                async with u.transaction(scope,write=True) as repo:await repo.record_observation(obs("1"))
                with self.assertRaises(IntegrityError):
                    async with u.transaction(scope,write=True) as repo:await repo.record_observation(obs("2","BAD_ACTOR"))
                ready=asyncio.Event()
                async def cancelled():
                    async with u.transaction(scope,write=True) as repo:
                        await repo.record_observation(obs("3"));ready.set();await asyncio.sleep(60)
                task=asyncio.create_task(cancelled())
                await asyncio.wait_for(ready.wait(),10);task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
                self.assertEqual(engine.pool.checkedout(),0)
            finally:await u.close()
        asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
        with self.engine.begin() as c:
            M.set_schema(c,s)
            self.assertEqual(c.execute(text("SELECT mention_id FROM lre_citation")).scalars().all(),["M1"])
            self.assertEqual(c.execute(text("SELECT event_id FROM lre_treatment_event")).scalars().all(),["E1"])

if __name__=="__main__":unittest.main()
