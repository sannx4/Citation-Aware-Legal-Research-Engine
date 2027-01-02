"""Offline acceptance tests. All PDFs and approvals here are synthetic fixtures."""
from __future__ import annotations
import hashlib,json,csv,io,time,unittest,tempfile
from contextlib import redirect_stdout,closing
from pathlib import Path
from unittest.mock import patch
import fitz
from src.ingestion.commercial_acquisition import (inventory,SchemaState,AuthorizedFetcher,SourceAdapter,RateBudget,Response,Denied,FetchFailure,download,inspect_listing,network_decision,INVENTORY_FIELDS)
from src.ingestion.commercial_intake import atomic_csv,intake,sha_file,connect
from src.ingestion.commercial_pilot import normalize_metadata,plan_pilot
from src.ingestion.commercial_review import review_version,list_reviews
from src.ingestion.commercial_provenance import canonical_pages,enrich_document,adapt_document
from src.ingestion.commercial_ocr_benchmark import edit_distance,benchmark,inspect_pdf_pages
from src.ingestion.checkpoint_downloader import checkpoint_download_file
from src.ingestion.robots_checker import check_single_url
from src.ingestion.commercial_ops import acquire
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"tests/fixtures/commercial_011_020"
ROBOTS=b"User-agent: *\nDisallow:\n"
URL="https://example.org/doc.pdf"
class FakeClock:
    def __init__(self):self.t=0
    def now(self):return self.t
    def sleep(self,s):self.t+=s
class Transport:
    def __init__(self,responses):self.responses=list(responses);self.calls=[]
    def get(self,url,timeout):
        self.calls.append(url)
        if not self.responses:raise AssertionError("unexpected network request "+url)
        x=self.responses.pop(0)
        if isinstance(x,BaseException):raise x
        status,headers,body=x
        return Response(status,headers,iter([body]),lambda:None)
def robots(body=ROBOTS,status=200):return (status,{"content-type":"text/plain"},body)
def pdf():
    with fitz.open() as d:
        d.new_page().insert_text((72,72),"Synthetic fixture only")
        return d.tobytes()
def pres(data):return (200,{"content-type":"application/pdf"},data)
class CommercialOpsTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.raw=self.root/"data/raw";self.raw.mkdir(parents=True);self.state=self.root/"data/processed/commercial"
        self.pol=self.raw/"commercial_source_policy.csv";self.inv=self.raw/"source_inventory.csv"
        self.schema=SchemaState(self.state/"schema");self.clock=FakeClock()
        self.approve();self.schema.review("local",FIX/"listing_v1.json","fixture reviewer","synthetic only")
    def approve(self,status="APPROVED",network="APPROVED",scope="research",host="example.org"):
        atomic_csv(self.pol,["source","status","scopes","allowed_hosts","evidence","reviewed_on","expires_on"],[dict(source="local",status=status,scopes=scope,allowed_hosts=host,evidence="synthetic",reviewed_on="2000-01-01",expires_on="")])
        r={k:"" for k in INVENTORY_FIELDS};r.update(source="local",owner="fixture",homepage="https://example.org",access_method="APPROVED_API",format="PDF",update_schedule="UNKNOWN",review_owner="fixture",network_status=network,network_scopes=scope,network_hosts=host,network_evidence="fixture",reviewed_on="2000-01-01",listing_contract="reviewed_json_v1")
        atomic_csv(self.inv,sorted(INVENTORY_FIELDS),[r])
    def adapter(self,rs):
        t=Transport(rs);a=SourceAdapter("local",AuthorizedFetcher(self.pol,self.inv,self.schema,t,RateBudget(self.clock.now,self.clock.sleep)));return a,t
    def test_inventory_all_pending(self):
        self.assertEqual(len(inventory(ROOT/"data/raw/source_inventory.csv")),6)
        self.assertTrue(all(r["network_status"]=="PENDING" for r in inventory(ROOT/"data/raw/source_inventory.csv").values()))
    def test_pending_blocks_no_network(self):
        self.approve(status="PENDING");a,t=self.adapter([])
        with self.assertRaises(Denied):a.content(URL,"research")
        self.assertEqual(t.calls,[])
    def test_network_permission_separate(self):
        self.approve(network="PENDING");a,t=self.adapter([])
        with self.assertRaises(Denied):a.content(URL,"research")
        self.assertEqual(t.calls,[])
    def test_revoked_scope(self):
        self.approve(scope="commercial");a,t=self.adapter([])
        with self.assertRaises(Denied):a.content(URL,"research")
        self.assertEqual(t.calls,[])
    def test_robots_disallowed(self):
        a,t=self.adapter([robots(b"User-agent: *\nDisallow: /doc.pdf\n")])
        with self.assertRaisesRegex(Denied,"robots_disallowed"):a.content(URL,"research")
        self.assertEqual(t.calls,["https://example.org/robots.txt"])
    def test_robots_unavailable(self):
        a,t=self.adapter([robots(status=404)])
        with self.assertRaises(Denied):a.content(URL,"research")
        self.assertEqual(len(t.calls),1)
    def test_unknown_redirect(self):
        a,t=self.adapter([robots(),(302,{"location":"https://unknown.org/file.pdf"},b"")])
        with self.assertRaises(Denied):a.content(URL,"research")
        self.assertEqual(t.calls,["https://example.org/robots.txt",URL])
    def test_allowed_redirect_checks_robots_again(self):
        b=pdf();a,t=self.adapter([robots(),(302,{"location":"/new.pdf"},b""),robots(),pres(b)])
        self.assertEqual(a.content(URL,"research"),(b,"https://example.org/new.pdf"));self.assertEqual(len(t.calls),4)
    def test_legacy_direct_download_blocked(self):
        with self.assertRaises(Denied):checkpoint_download_file("A",URL,self.raw/"A.pdf")
        self.assertFalse(check_single_url(URL).allowed)
    def test_rate_budget(self):
        a,t=self.adapter([robots(),pres(pdf())]);a.content(URL,"research")
        self.assertGreaterEqual(self.clock.t,2)
    def test_listing_contract(self):
        p=json.loads((FIX/"listing_v1.json").read_text());p["records"][0]["pdf_url"]=URL
        a,t=self.adapter([robots(),(200,{"content-type":"application/json"},json.dumps(p).encode())])
        self.assertEqual(len(a.listing("https://example.org/list","research")),1)
    def test_drift_sticky(self):
        self.schema.observe("local",json.loads((FIX/"listing_optional.json").read_text()))
        with self.assertRaises(ValueError):self.schema.observe("local",json.loads((FIX/"listing_breaking.json").read_text()))
        a,t=self.adapter([])
        with self.assertRaises(Denied):a.content(URL,"research")
        with self.assertRaises(Denied):self.schema.observe("local",json.loads((FIX/"listing_v1.json").read_text()))
        self.assertEqual(t.calls,[])
        self.schema.review("local",FIX/"listing_v1.json","reviewer","fixture")
        self.schema.require("local")
    def test_retry_after_and_idempotent(self):
        b=pdf();a,t=self.adapter([robots(),(429,{"retry-after":"7"},b""),robots(),pres(b),robots()])
        waits=[]
        r=download(a,URL,"research","A","A.pdf",self.state/"acq",sleep=waits.append)
        self.assertEqual(r["status"],"READY");self.assertEqual(waits,[7])
        self.assertEqual(download(a,URL,"research","A","A.pdf",self.state/"acq")["status"],"UNCHANGED")
        self.assertEqual(len(list((self.state/"acq/objects").rglob("*.pdf"))),1)
    def test_timeout_recovers(self):
        b=pdf();a,t=self.adapter([robots(),TimeoutError("timeout"),robots(),pres(b)])
        r=download(a,URL,"research","A","A.pdf",self.state/"acq",sleep=lambda _:None)
        self.assertEqual(r["status"],"READY")
    def test_interrupted_retry_checkpoint(self):
        a,t=self.adapter([robots(),(429,{"retry-after":"7"},b"")])
        def interrupt(_):raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):download(a,URL,"research","A","A.pdf",self.state/"acq",sleep=interrupt)
        a,t=self.adapter([])
        self.assertEqual(download(a,URL,"research","A","A.pdf",self.state/"acq")["status"],"RETRY_DEFERRED")
        self.assertFalse(t.calls)
        with patch("src.ingestion.commercial_acquisition.time.time",return_value=time.time()+20):
            a,t=self.adapter([robots(),pres(pdf())])
            r=download(a,URL,"research","A","A.pdf",self.state/"acq",sleep=lambda _:None)
        self.assertEqual(r["status"],"READY");self.assertEqual(len(r["attempts"]),2)
    def test_invalid_content_quarantine(self):
        a,t=self.adapter([robots(),pres(b"<html>")])
        r=download(a,URL,"research","A","A.pdf",self.state/"acq")
        self.assertEqual(r["status"],"FAILED");self.assertEqual(len(list((self.state/"acq/quarantine").glob("*.json"))),1)
    def test_invalid_mime_quarantine(self):
        a,t=self.adapter([robots(),(200,{"content-type":"text/html"},b"<html>")])
        self.assertEqual(download(a,URL,"research","A","A.pdf",self.state/"acq")["status"],"FAILED")
        self.assertEqual(len(list((self.state/"acq/quarantine").glob("*.json"))),1)
    def test_expected_hash_mismatch(self):
        a,t=self.adapter([robots(),pres(pdf())])
        self.assertEqual(download(a,URL,"research","A","A.pdf",self.state/"acq",expected_sha256="0"*64)["status"],"FAILED")
    def local_manifest(self):
        self.approve(host="")
        f=self.raw/"sample_cases/A.pdf";f.parent.mkdir(exist_ok=True);f.write_bytes(pdf())
        m=self.raw/"manifest_deduped.csv";atomic_csv(m,["document_id","source","document_type","title","court","year","file_name","file_path","url"],[dict(document_id="A",source="local",document_type="judgment",title="Fixture",court="SC",year="2017",file_name="A.pdf",file_path="",url="")]);return m,f
    def test_pilot_no_evidence(self):
        m,f=self.local_manifest()
        r=plan_pilot(self.root,m,self.pol,ROOT/"data/raw/commercial_pilot_evidence_template.csv","research")
        self.assertEqual(r["real_reviewed_local_documents"],0);self.assertEqual(r["excluded"][0]["reason"],"real_source_evidence_required")
    def test_normalization_no_decision_from_filing(self):
        r=normalize_metadata({"court":"SC","year":"2017","case_number":"W.P. 20/2020"})
        self.assertEqual(r["filing_year"],2020);self.assertIsNone(r["decision_year"])
        self.assertEqual(r["court"],"Supreme Court of India")
    def test_conflicting_dates(self):
        r=normalize_metadata({"decision_date":"2026-01-01","decision_date_evidence":"a","alternate_decision_date":"2026-02-01","alternate_decision_date_evidence":"b"})
        self.assertIsNone(r["decision_date"]);self.assertIn("decision_date_conflict",r["issues"])
    def test_revision_and_append_only(self):
        m,f=self.local_manifest();orig=sha_file(f)
        with redirect_stdout(io.StringIO()):intake(self.root,m,self.pol,"research")
        f.write_bytes(pdf());new=sha_file(f);self.assertNotEqual(new,orig)
        with redirect_stdout(io.StringIO()):intake(self.root,m,self.pol,"research")
        with self.assertRaises(ValueError):review_version(self.state,self.pol,"A",new,"APPROVE_REVISION","fixture","fixture","research","0"*64)
        r=review_version(self.state,self.pol,"A",new,"APPROVE_REVISION","fixture","fixture","research",orig)
        self.assertEqual(r["status"],"CURRENT");self.assertEqual(len(list_reviews(self.state)["ledger"]),1)
        with closing(connect(self.state)) as c:
            self.assertEqual(c.execute("SELECT status FROM versions WHERE sha256=?",(orig,)).fetchone()[0],"SUPERSEDED")
            with self.assertRaises(Exception):c.execute("DELETE FROM version_reviews")
    def test_provenance_offsets(self):
        pages=[{"page_number":1,"text":"தமிழ்"},{"page_number":2,"text":""},{"page_number":3,"text":"last  "}]
        text,spans=canonical_pages(pages);doc={"document_id":"A","sha256":"0"*64,"text":text,"pages":3,"page_data":pages}
        d=enrich_document(doc,{"source":"local"})
        self.assertEqual(adapt_document(d),d)
        self.assertEqual(text[spans[0]["start"]:spans[0]["end"]],"தமிழ்");self.assertEqual(text[spans[2]["start"]:spans[2]["end"]],"last")
        self.assertEqual(adapt_document(doc)["schema_version"],1)
        d["text"]+=" tampered"
        with self.assertRaises(ValueError):adapt_document(d)
    def test_ocr_metrics_and_fixture(self):
        self.assertEqual(edit_distance("abc","axc"),1)
        r=benchmark(FIX/"ocr_synthetic.jsonl",self.state/"ocr.json",True)
        self.assertEqual(r["dataset"],"SYNTHETIC_FIXTURE");self.assertEqual(len(r["pages"]),4)
        self.assertTrue(any(x["needs_review"] for x in r["pages"]))
        with self.assertRaises(ValueError):benchmark(FIX/"ocr_synthetic.jsonl",self.state/"ocr.json",False)
    def test_ocr_page_inspection(self):
        p=self.raw/"A.pdf";p.write_bytes(pdf())
        r=inspect_pdf_pages(p);self.assertEqual(r["pages"][0]["page_number"],1)
        self.assertTrue(r["pages"][0]["needs_ocr_review"])
if __name__=="__main__":unittest.main()
