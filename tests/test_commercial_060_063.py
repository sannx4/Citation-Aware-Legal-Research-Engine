"""Days 060–063 regression tests; all data here is fictional."""
from dataclasses import asdict
from datetime import date
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.processing import commercial_phase2_gate as g
from src.commercial_backend.domain import GateSummary
from src.commercial_backend.application import GateService
from src.commercial_backend.legacy_adapter import LocalGateRepository
from src.commercial_backend.architecture import check_layers
from src.commercial_backend.__main__ import init_env

SETTINGS_DEPS=bool(importlib.util.find_spec("pydantic_settings"))
DB_DEPS=bool(importlib.util.find_spec("sqlalchemy"))
RID="a"*32
def write_jsonl(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")

class Phase2GateTests(unittest.TestCase):
    def test_baseline_separate_from_actual(self):
        r=g.parse_unittest("Ran 321 tests in 1s\nOK (skipped=2)\n",0)
        self.assertEqual(g.BASELINE["tests_passed"],303)
        self.assertEqual(r["passed"],319)

    def test_failure_counts(self):
        r=g.parse_unittest("Ran 9 tests in 1s\nFAILED (failures=1, errors=2, skipped=1)\n",1)
        self.assertEqual((r["status"],r["passed"],r["skipped"]),("FAIL",5,1))

    def test_unparsed_fails_closed(self):
        self.assertEqual(g.parse_unittest("OK",0)["status"],"UNPARSED")

    def test_zero_tests_not_pass(self):
        self.assertEqual(g.parse_unittest("Ran 0 tests in 0s\nOK",0)["status"],"FAIL")

    def test_json_stdout_with_notice(self):
        self.assertEqual(g.last_object("Notice\n{\n \"status\": \"BLOCKED\"\n}\n")["status"],"BLOCKED")

    def test_invalid_tail(self):
        with self.assertRaises(ValueError):g.last_object('{"status":"OK"}\nnot JSON')

    def test_ambiguity_adapter_exact_semantics(self):
        rows=[{"citation_text":"A v. B"},{"citation_text":"C v. D"},{"citation_text":"(2000) 1 SCC 1"}]
        adapter=SimpleNamespace(group_citation_events=lambda x:{"event":x},
            mention_alias_key=lambda x:x,is_case_name=lambda x:" v. " in x,
            is_reporter_citation=lambda x:"SCC" in x)
        self.assertEqual(len(g.ambiguity_groups(rows,adapter)),1)
        self.assertEqual(g.ambiguity_groups(rows[:2],adapter),[])

    def test_manifest_never_verifies(self):
        r=g.issue("CANDIDATE","input.jsonl","a"*64,0,{"citation":"fictional"},"review")
        self.assertFalse(r["publication_allowed"])
        self.assertIsNone(r["reviewer"])
        self.assertEqual(r["review_state"],"PENDING_INDEPENDENT_REVIEW")

    def test_frozen_hash_detects_change(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve();p=root/g.INPUTS[0];p.parent.mkdir(parents=True);p.write_bytes(b"a")
            before=g.freeze(root);p.write_bytes(b"b");after=g.freeze(root)
            self.assertNotEqual(before[g.INPUTS[0]]["sha256"],after[g.INPUTS[0]]["sha256"])

    def test_outside_output_denied(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve()
            with self.assertRaises(ValueError):
                g.command_output(root,{"returncode":0,"result":{"output":str(root)}},"nested-qa")

    def test_queue_flagged_and_control_no_reviews_fabricated(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve();p=root/"data/processed/canonical_citation_registry.jsonl"
            write_jsonl(p,[{"case_id":"C1","canonical_name":"Synthetic flagged","needs_review":True},
                           {"case_id":"C2","canonical_name":"Synthetic control","needs_review":False}])
            queue,counts,errors=g.collect_queue(root,{})
            self.assertEqual(counts["AUTHORITY_FLAGGED"]["queued"],1)
            self.assertEqual(counts["AUTHORITY_UNFLAGGED_CONTROL"]["queued"],1)
            self.assertEqual(counts["AUTHORITY_FLAGGED"]["reviewed"],0)
            self.assertTrue(errors)
            self.assertTrue(all(not row["publication_allowed"] for row in queue))

    def test_gate_writes_blocked_report_even_green_fixture_commands(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve()
            def fake(root,folder,label,args,timeout):
                if label=="regression":return {"returncode":0,"summary":g.parse_unittest("Ran 304 tests in 1s\nOK (skipped=1)",0)}
                return {"returncode":0,"result":{"status":"FIXTURE_ONLY"}}
            with patch.object(g,"run_cmd",side_effect=fake),patch.object(g,"collect_queue",return_value=([],{},[])):
                r=g.gate(root)
            self.assertEqual(r["status"],"BLOCKED_PHASE2_RELEASE")
            self.assertEqual(r["verified_legal_links"],0)
            self.assertFalse(r["publication_allowed"])
            self.assertTrue((Path(r["output"])/"input_hashes_before.json").is_file())
            self.assertTrue((Path(r["output"])/"review_manifest.jsonl").is_file())

class ArchitectureTests(unittest.TestCase):
    def test_layer_directions(self):
        import src.commercial_backend as package
        self.assertEqual(check_layers(Path(package.__file__).parent),[])

    def test_infrastructure_import_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for n in ("application","domain","ports"):(root/(n+".py")).write_text("",encoding="utf-8")
            (root/"domain.py").write_text("import sqlalchemy",encoding="utf-8")
            self.assertTrue(check_layers(root))

    def test_port_injection(self):
        expected=GateSummary(RID,"BLOCKED_PHASE2_RELEASE",2,("review_pending",))
        svc=GateService(SimpleNamespace(get_summary=lambda _:expected))
        self.assertEqual(asdict(svc.get_review_state(RID))["review_count"],2)

    def test_traversal_rejected(self):
        svc=GateService(SimpleNamespace(get_summary=lambda _:None))
        with self.assertRaises(ValueError):svc.get_review_state("../private")

    def test_adapter_preserves_blocked_state(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);folder=root/"data/processed/commercial/phase2_gate"/RID;folder.mkdir(parents=True)
            p=folder/"report.json"
            report={"status":"BLOCKED_PHASE2_RELEASE","review_manifest_rows":1,
                    "blockers":["review_pending"],"publication_allowed":False,"verified_legal_links":0}
            p.write_text(json.dumps(report),encoding="utf-8")
            svc=GateService(LocalGateRepository(root))
            self.assertFalse(svc.get_review_state(RID).publication_allowed)
            report["publication_allowed"]=True;p.write_text(json.dumps(report),encoding="utf-8")
            with self.assertRaises(ValueError):svc.get_review_state(RID)

    def test_env_non_overwrite_and_no_secret_output(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve()
            first=init_env(root);p=root/first["path"];data=p.read_bytes()
            second=init_env(root)
            self.assertEqual(second["status"],"EXISTS_UNCHANGED")
            self.assertEqual(p.read_bytes(),data)
            self.assertNotIn("PASSWORD",json.dumps(first))

@unittest.skipUnless(SETTINGS_DEPS,"install optional backend lock in dedicated venv")
class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.clean=patch.dict(os.environ,{k:v for k,v in os.environ.items() if not k.upper().startswith("LEGAL_BACKEND_")},clear=True)
        self.clean.start();self.addCleanup(self.clean.stop)

    def test_research_missing_secrets(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings()

    def test_commercial_missing_secrets(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings(mode="commercial")

    def test_test_no_network_permission(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings(mode="test").require_live()

    def test_weak_or_reused_secret_rejected(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings(postgres_password="example",redis_password="b"*64)
        with self.assertRaises(ValueError):Settings(postgres_password="a"*64,redis_password="a"*64)

    def test_config_precedence_and_redaction(self):
        from src.commercial_backend.settings import load_settings
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve();init_env(root)
            with patch.dict(os.environ,{"LEGAL_BACKEND_POSTGRES_PORT":"55433"}):
                s=load_settings(root)
                self.assertEqual(s.postgres_port,55433)
                self.assertNotIn(s.postgres_password.get_secret_value(),json.dumps(s.public()))
                self.assertNotIn(s.redis_password.get_secret_value(),json.dumps(s.public()))
                self.assertFalse(s.public()["publication_allowed"])

    def test_remote_host_rejected(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings(mode="test",postgres_host="0.0.0.0")

    def test_equal_ports_rejected(self):
        from src.commercial_backend.settings import Settings
        with self.assertRaises(ValueError):Settings(mode="test",postgres_port=56379)

@unittest.skipUnless(DB_DEPS,"install optional backend SQLAlchemy lock")
class RelationalTests(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine,event
        from src.commercial_backend.models import Base
        self.engine=create_engine("sqlite://")
        @event.listens_for(self.engine,"connect")
        def fks(dbapi,rec):
            dbapi.execute("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)

    def test_postgresql_ddl_compiles(self):
        from src.commercial_backend.database import ddl
        ddl_text=ddl()
        self.assertIn("CREATE TABLE lre_provision_version",ddl_text)
        self.assertIn("fk_member_mapping",ddl_text)
        self.assertIn("TIMESTAMP WITH TIME ZONE",ddl_text)
        self.assertNotIn("DROP TABLE",ddl_text)

    def test_schema_structure(self):
        from src.commercial_backend.database import schema_state
        with self.engine.connect() as c:
            r=schema_state(c)
        self.assertEqual(r["status"],"STRUCTURE_MATCH")
        self.assertEqual(r["present_tables"],18)

    def test_schema_drift_detected(self):
        from src.commercial_backend.database import schema_state
        from sqlalchemy import text
        with self.engine.begin() as c:
            c.execute(text("ALTER TABLE lre_tenant ADD COLUMN unexpected TEXT"))
            self.assertEqual(schema_state(c)["status"],"SCHEMA_DRIFT")

    def test_constraint_probe_and_rollback(self):
        from src.commercial_backend.schema_probe import verify_constraints
        from src.commercial_backend.models import Tenant
        from sqlalchemy import select,func
        with self.engine.connect() as c:
            r=verify_constraints(c)
            self.assertGreaterEqual(r["checks"],18)
            c.rollback()
            self.assertEqual(c.execute(select(func.count()).select_from(Tenant.__table__)).scalar_one(),0)

    def test_dataset_approval_label_requires_evidence(self):
        from sqlalchemy import insert
        from sqlalchemy.exc import IntegrityError
        from src.commercial_backend.models import Tenant,Dataset
        with self.engine.begin() as c:
            c.execute(insert(Tenant.__table__).values(tenant_id="t",label="synthetic"))
            with self.assertRaises(IntegrityError):
                with c.begin_nested():
                    c.execute(insert(Dataset.__table__).values(tenant_id="t",dataset_id="x",kind="APPROVED_COMMERCIAL"))

if __name__=="__main__":
    unittest.main()
