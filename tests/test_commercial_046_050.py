from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import unittest,json,sqlite3
import fitz
from src.citations.commercial_temporal_benchmark import demo,evaluate as temporal_eval
from src.citations.commercial_temporal_demo import fixture
from src.citations.commercial_review_queue import issue,add_issues,list_queue,decide,connect,import_legacy
from src.ingestion.commercial_release import hash_value
from src.ingestion.commercial_intake import sha_file
from src.processing.commercial_evidence import digest
from src.statutes.commercial_statute_audit import EditionContext,edition_audit,sample,evaluate
from src.statutes.commercial_statute_linker import link_text,provision_index,link_chunks,csv_adapter

ROOT=Path(__file__).resolve().parents[1]
def prov(s="IPC_1860",n="4",typ="SECTION",**kw):
    return {"statute_id":s,"provision_type":typ,"number":n,"provision_id":f"{s}_{typ}_{n}","text":"4. Example body.","title":"Example","needs_review":False,**kw}
class Day46Tests(unittest.TestCase):
    def test_temporal(self):
        r=demo(ROOT);self.assertEqual(r["metrics"],{"tp":11,"fp":0,"fn":0,"precision":1.0,"recall":1.0,"f1":1.0});self.assertEqual(r["unsafe_legal_label_count"],0)
    def test_fake_good_law(self):
        ctx,rows,env=fixture(ROOT)
        g={"query_id":"bad","as_of":"2025-01-01","knowledge_as_of":"2025-01-01","scope":ctx.scope,"release_id":ctx.rid,"stratum":"negative","expected_observations":[],"expected_status":"GOOD_LAW"}
        with self.assertRaises(ValueError):temporal_eval(ctx,env,[g],True)
    def test_missing_observations_measured(self):
        ctx,rows,env=fixture(ROOT)
        p=next(r for r in rows if r["kind"]=="TREATMENT")
        g={"query_id":"missing","as_of":"2025-01-01","knowledge_as_of":"2025-01-01","scope":ctx.scope,"release_id":ctx.rid,"stratum":"negative","expected_observations":[p],"expected_status":"OBSERVATION_SNAPSHOT_ONLY"}
        self.assertEqual(temporal_eval(ctx,[],[g],True)["metrics"]["fn"],1)
class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.p=issue("DECISION_DATE","legacy.jsonl","a"*64,0,{"document_id":"X"},["CONFLICT"])
        self.iid=hash_value(self.p)
    def request(self,prev=None,action="DEFER"):
        return {"previous_id":prev,"reviewer":"fixture reviewer","evidence_ref":"fixture only","notes":"test","action":action}
    def test_idempotent_and_history(self):
        self.assertEqual(add_issues(self.root,[self.p]),1);self.assertEqual(add_issues(self.root,[self.p]),0)
        r=decide(self.root,self.iid,self.request());decide(self.root,self.iid,self.request(r["decision_id"],"CONFIRM_OBSERVATION"))
        q=list_queue(self.root)[0];self.assertEqual(len(q["history"]),2);self.assertFalse(q["publication_allowed"])
    def test_stale_and_immutable(self):
        add_issues(self.root,[self.p]);decide(self.root,self.iid,self.request())
        with self.assertRaisesRegex(ValueError,"stale_review"):decide(self.root,self.iid,self.request())
        with closing(connect(self.root)) as c:
            with self.assertRaises(sqlite3.IntegrityError):c.execute("DELETE FROM decisions")
    def test_import_legacy_readonly(self):
        p=self.root/"data/processed/judgment_dates.jsonl";p.parent.mkdir(parents=True);p.write_text(json.dumps({"document_id":"X","date_source":"source_url_filename"})+"\n")
        h=sha_file(p);self.assertEqual(import_legacy(self.root)["added"],1);self.assertEqual(sha_file(p),h)
class StatuteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        path=self.root/"data/raw/statutes/sample.pdf";path.parent.mkdir(parents=True)
        with fitz.open() as pdf:
            page=pdf.new_page();page.insert_text((40,40),"Fictional edition for tests\n4. Example body.\nExample")
            pdf.save(path)
        self.path=path;self.h=sha_file(path);self.s="IPC_1860"
        self.d={"statute_id":self.s,"file_name":"sample.pdf","sha256":self.h}
        self.ctx=EditionContext(self.root,[self.d]);self.p=prov()
        self.m={"statute_id":self.s,"file_name":"sample.pdf","source_url":"https://example.invalid/fixture"}
    def span(self,part):
        t=self.ctx.native(self.s,0);a=t.index(part)
        return {"page_index":0,"pdf_sha256":self.h,"page_text_sha256":digest(t),"start_char":a,"end_char":a+len(part),"text":part}
    def test_editions_blocked(self):
        r=edition_audit(self.ctx,[self.m],[self.p]);self.assertEqual(len(r),8);self.assertTrue(all(x["edition_state"]=="BLOCKED_UNVERIFIED_EDITION" for x in r))
    def test_hash_mismatch(self):
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"hash_mismatch"):self.ctx.native(self.s,0)
    def test_gold_exact(self):
        g={"statute_id":self.s,"candidate_id":self.p["provision_id"],"candidate_sha256":hash_value(self.p),"expected_present":True,"pdf_sha256":self.h,"reviewer":"test","evidence_ref":"test","independent_reference":"test","synthetic":False,"body_spans":[self.span("4. Example body.")],"heading_span":self.span("Example"),"number":"4","provision_type":"SECTION"}
        r=evaluate(self.ctx,[self.p],[g]);self.assertEqual(r["sample_identity_coverage"],1);self.assertEqual(r["body_exact_accuracy"],1)
        g["body_spans"][0]["text"]="tampered"
        with self.assertRaisesRegex(ValueError,"evidence_mismatch"):evaluate(self.ctx,[self.p],[g])
    def test_no_gold(self):self.assertIsNone(evaluate(self.ctx,[self.p],[])["sample_identity_precision"])
    def test_sample_target(self):
        r=sample([self.p,prov("CONST_INDIA_1950","370","ARTICLE")]);self.assertEqual(len(r),2)
class LinkTests(unittest.TestCase):
    def setUp(self):self.provs=[prov(),prov("CRPC_1973","4"),prov("CONST_INDIA_1950","21","ARTICLE"),prov(n="5")]
    def links(self,text):return link_text(text,"SYNTH","C",provision_index(self.provs))
    def test_direct(self):
        r=self.links("Under Section 4 of the IPC.")[0];self.assertEqual(r["status"],"EXPLICIT_LOCAL_PROVISION_MATCH");self.assertEqual(r["statute_id"],"IPC_1860");self.assertFalse(r["publication_allowed"])
    def test_cross_sentence(self):
        for text in ("IPC. Section 4 applies.","Section 4. IPC applies.","I.P.C. Section 4 applies.","IPC; Section 4 applies."):
            with self.subTest(text=text):self.assertEqual(self.links(text)[0]["status"],"UNRESOLVED_NO_EXPLICIT_ACT")
    def test_ambiguous(self):
        for text in ("Section 4 of IPC or CrPC.","Section 4 of I.P.C. or CrPC."):
            self.assertEqual(self.links(text)[0]["status"],"UNRESOLVED_AMBIGUOUS_ACT")
    def test_nested(self):
        r=self.links("Section 4(2) IPC")[0];self.assertEqual(r["status"],"PARTIAL_PARENT_ONLY");self.assertEqual(r["subreference"],"(2)")
    def test_list(self):
        r=self.links("Sections 4 and 5 of IPC");self.assertEqual([x["status"] for x in r],["EXPLICIT_LOCAL_PROVISION_MATCH"]*2)
    def test_missing_and_bare(self):
        self.assertEqual(self.links("Section 99 of IPC")[0]["status"],"UNRESOLVED_PROVISION_MISSING")
        self.assertEqual(self.links("Article 21 is relevant.")[0]["status"],"UNRESOLVED_NO_EXPLICIT_ACT")
    def test_article(self):self.assertEqual(self.links("Article 21 of the Constitution")[0]["statute_id"],"CONST_INDIA_1950")
    def test_duplicate(self):
        r=link_text("Section 4 IPC","X","Y",provision_index([self.provs[0],self.provs[0]]))[0];self.assertEqual(r["status"],"UNRESOLVED_DUPLICATE_PROVISION")
    def test_range(self):self.assertEqual(self.links("Sections 4 to 5 IPC")[0]["status"],"UNRESOLVED_RANGE")
    def test_exact_spans_and_csv(self):
        text="Section 4 of IPC";r=link_chunks([{"document_id":"X","chunk_id":"Y","text":text}],self.provs)[0]
        self.assertEqual(text[r["start_char"]:r["end_char"]],r["text"])
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"links.csv";csv_adapter(p,[r]);self.assertIn("resolution_status",p.read_text())
    def test_type(self):self.assertEqual(self.links("Article 4 IPC")[0]["status"],"UNRESOLVED_TYPE_MISMATCH")
