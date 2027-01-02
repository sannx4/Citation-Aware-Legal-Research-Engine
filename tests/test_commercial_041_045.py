"""Temporal regression, including real-path controls with isolated synthetic PDFs."""
import copy,io,json,sqlite3,tempfile,unittest
from contextlib import redirect_stdout,closing
from pathlib import Path
from datetime import datetime,timezone
import fitz
from src.citations.commercial_temporal_evidence import (parse_dates,date_range,normalize_review,evidence,ReleaseEvidence)
from src.citations.commercial_temporal_ledger import snapshot,append,load,connect,interval_status
from src.citations.commercial_temporal_ops import legacy_audit,date_audit,run_snapshot,treatment_candidates
from src.citations.commercial_temporal_demo import fixture,demo
from src.ingestion.commercial_intake import atomic_csv,sha_file
from src.ingestion.commercial_release import milestone,create_release,hash_value
ROOT=Path(__file__).resolve().parents[1]
class TemporalFixtures(unittest.TestCase):
    def setUp(self):self.ctx,self.rows,self.env=fixture(ROOT)
    def snap(self,cutoff="2025-01-01",knowledge="2025-01-01",env=None):
        return snapshot(self.env if env is None else env,cutoff,knowledge,self.ctx.rid,self.ctx.created_at)
    def claim(self,did,kind="TREATMENT"):
        return next(r for r in self.rows if r["kind"]==kind and r["evidence"]["document_id"]==did)
    def test_exact_and_role_labels(self):
        r=parse_dates("Reserved on: 01/02/2020\nDate of judgment: 10 March 2020\nOrder dated 12.03.2020\nPublished on: 2021-01-01")
        self.assertEqual([(x["date_kind"],x["date_value"]) for x in r],[("RESERVED","2020-02-01"),("DECISION","2020-03-10"),("ORDER","2020-03-12"),("PUBLICATION","2021-01-01")])
    def test_invalid_dates(self):
        self.assertEqual(parse_dates("Decided on 31/02/2020"),[])
        with self.assertRaises(ValueError):date_range("EXACT","2020-02-30")
    def test_year_range(self):
        self.assertEqual(date_range("YEAR","2020"),("2020-01-01","2020-12-31"))
        self.assertEqual(parse_dates("Case number 2020; Decision year: 2019")[0]["precision"],"YEAR")
    def test_no_case_year_inference(self):self.assertEqual(parse_dates("Civil Appeal No. 120 of 2019. URL: /2020-01-01.pdf"),[])
    def test_url_only_audit(self):
        r=legacy_audit([dict(document_id="A",decision_date="2020-01-01",date_source="source_url_filename",needs_review=True),dict(document_id="B",decision_date="2020-02-01",date_source="document_text",source_url_agrees=False)])
        self.assertEqual((r["url_only"],r["text_url_disagreements"],r["accepted_dates"]),(1,1,0))
    def test_bad_date_role(self):
        r=next(r for r in self.rows if r["kind"]=="DATE" and r["date_kind"]=="RESERVED").copy();r["date_kind"]="DECISION"
        with self.assertRaisesRegex(ValueError,"date_label_or_value"):normalize_review(r,self.ctx)
    def test_bad_date_value(self):
        r=next(r for r in self.rows if r["kind"]=="DATE").copy();r["date_value"]="2010-01-11"
        with self.assertRaisesRegex(ValueError,"date_label_or_value"):normalize_review(r,self.ctx)
    def test_proposition_bounded(self):
        p=normalize_review(self.claim("SYNTH_NARROW"),self.ctx)
        self.assertEqual(p["treatment_scope"],"PROPOSITION");self.assertEqual(p["referenced_paragraph"],"12");self.assertFalse(p["eligible_for_legal_state_update"])
        self.assertEqual(p["legal_effect"],"NOT_ADJUDICATED")
    def test_proposition_missing(self):
        r=self.claim("SYNTH_NARROW").copy();r.pop("proposition_evidence")
        with self.assertRaisesRegex(ValueError,"proposition_scope_requires"):normalize_review(r,self.ctx)
    def test_proposition_wrong_target(self):
        r=self.claim("SYNTH_NARROW").copy();r["proposition_evidence"]=self.ctx.select("SYNTH_PARTY","Cloud v. Sky")
        with self.assertRaisesRegex(ValueError,"proposition_version_or_scope"):normalize_review(r,self.ctx)
    def test_wrong_para(self):
        r=self.claim("SYNTH_NARROW").copy();r["referenced_paragraph"]="13"
        with self.assertRaisesRegex(ValueError,"paragraph_label_not"):normalize_review(r,self.ctx)
    def test_nested_span(self):
        r=copy.deepcopy(self.claim("SYNTH_NARROW"));r["predicate_span"]["text"]="overrule"
        with self.assertRaisesRegex(ValueError,"nested_span_mismatch"):normalize_review(r,self.ctx)
    def test_party_not_judicial(self):
        p=normalize_review(self.claim("SYNTH_PARTY"),self.ctx);self.assertFalse(p["judicial_affirmed_claim"]);self.assertFalse(p["eligible_for_legal_state_update"])
    def test_negative_unknown_effect(self):
        p=normalize_review(self.claim("SYNTH_FUTURE"),self.ctx);self.assertTrue(p["judicial_affirmed_claim"]);self.assertEqual(p["legal_effect_confidence"],"UNASSESSED")
    def test_history_not_legal_effect(self):
        p=normalize_review(self.claim("SYNTH_APPEAL","HISTORY"),self.ctx)
        self.assertEqual(p["relationship"],"APPELLATE_RELATIONSHIP");self.assertEqual(p["history_type"],"REMANDED");self.assertEqual(p["legal_effect"],"NOT_ADJUDICATED")
    def test_court_metadata_no_rank(self):
        r=dict(kind="COURT_METADATA",reviewer="fixture",evidence_ref="TEST ONLY",
               evidence=self.ctx.select("SYNTH_OLD","Fable v. Parable"),
               court="Fictional Court",jurisdiction="Fictional",bench_size=3)
        p=normalize_review(r,self.ctx);self.assertNotIn("rank",p)
        env=self.env+[dict(record_id=hash_value(p),recorded_at="2024-02-02T00:00:00+00:00",payload=p)]
        m=self.snap(env=env)["court_metadata"]["SYNTH_OLD"];self.assertEqual(m["bench_size"],3)
        r["bench_size"]=0
        with self.assertRaisesRegex(ValueError,"invalid_bench_size"):normalize_review(r,self.ctx)
    def test_later_target_excluded(self):
        p=copy.deepcopy(next(x["payload"] for x in self.env if x["payload"]["kind"]=="TREATMENT"))
        p["target_evidence"]=self.ctx.select("SYNTH_FUTURE","River v. Lake")
        p["target_available_at"]=self.ctx.created_at;p["event_id"]="SYNTH_REVERSE_CHRONOLOGY"
        env=self.env+[dict(record_id=hash_value(p),recorded_at="2024-02-02T00:00:00+00:00",payload=p)]
        self.assertEqual(self.snap(env=env)["counts"]["TARGET_DECISION_AFTER_SOURCE"],1)
    def test_self_history(self):
        r=self.claim("SYNTH_APPEAL","HISTORY").copy();r["target_evidence"]=r["evidence"]
        with self.assertRaisesRegex(ValueError,"self_relationship"):normalize_review(r,self.ctx)
    def test_missing_reviewer(self):
        r=self.claim("SYNTH_PARTY").copy();r["reviewer"]=""
        with self.assertRaisesRegex(ValueError,"review_evidence"):normalize_review(r,self.ctx)
    def test_future_excluded(self):
        r=self.snap("2018-12-31","2024-03-01")
        self.assertEqual(len(r["observations"]),3);self.assertNotIn("SYNTH_FUTURE",r["decision_dates"])
        self.assertEqual(r["counts"]["SOURCE_FUTURE"],2)
        self.assertNotIn("We overrule Fable",json.dumps(r))
    def test_year_boundary(self):
        r=self.snap("2020-06-30","2024-03-01");self.assertEqual(r["counts"]["SOURCE_DATE_RANGE_CROSSES_CUTOFF"],1)
        r=self.snap("2020-12-31","2024-03-01");self.assertEqual(len(r["observations"]),4)
    def test_missing_decision_date(self):
        r=self.snap();self.assertEqual(r["counts"]["SOURCE_DATE_UNKNOWN"],1);self.assertNotIn("SYNTH_UNKNOWN",r["decision_dates"])
    def test_date_conflicts(self):
        r=self.snap();self.assertEqual(r["counts"]["SOURCE_DATE_CONFLICT"],1);self.assertNotIn("SYNTH_CONFLICT",r["decision_dates"])
    def test_knowledge_release_boundary(self):
        r=self.snap("2018-12-31","2018-12-31");self.assertEqual(r["status"],"RELEASE_NOT_AVAILABLE_AT_KNOWLEDGE_CUTOFF");self.assertEqual(r["observations"],[])
    def test_review_recorded_after_cutoff(self):
        r=self.snap("2025-01-01","2024-02-01");self.assertEqual(r["counts"]["NOT_KNOWN_AT_CUTOFF"],18);self.assertFalse(r["observations"])
    def test_same_observation_different_reviewer(self):
        p=copy.deepcopy(self.env[-1]["payload"]);p["reviewer"]="SECOND_FIXTURE";p["evidence_ref"]="SECOND_FIXTURE"
        env=self.env+[dict(record_id=hash_value(p),recorded_at=self.env[-1]["recorded_at"],payload=p)]
        self.assertEqual(len(self.snap(env=env)["observations"]),5)
    def test_conflicting_observation_abstains(self):
        p=copy.deepcopy(self.env[-1]["payload"]);p["history_type"]="REVERSED"
        env=self.env+[dict(record_id=hash_value(p),recorded_at=self.env[-1]["recorded_at"],payload=p)]
        r=self.snap(env=env);self.assertEqual(r["counts"]["CONFLICTING_OBSERVATION"],1);self.assertEqual(len(r["observations"]),4)
    def test_no_legal_status_even_future_override(self):
        r=self.snap();self.assertEqual(len(r["observations"]),5);self.assertEqual(r["legal_status"],"NOT_DETERMINED");self.assertEqual(r["legal_state_updates"],0)
    def test_demo(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/"tests/fixtures/commercial_041_045";p.mkdir(parents=True)
            (p/"temporal_fixture.json").write_bytes((ROOT/"tests/fixtures/commercial_041_045/temporal_fixture.json").read_bytes())
            d=demo(root);self.assertEqual(d["real_documents_verified"],0);self.assertTrue(Path(d["output"]).is_file())
    def test_blocked_no_release(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);f=root/"legacy.jsonl";f.write_text(json.dumps({"document_id":"X","decision_date":"2010-01-01","date_source":"source_url_filename"})+"\n");h=sha_file(f)
            r=date_audit(root,f,"research");self.assertEqual(r["status"],"BLOCKED_NO_APPROVED_RELEASE");self.assertEqual(r["url_only"],1);self.assertEqual(h,sha_file(f))
            self.assertEqual(run_snapshot(root,"research",None,"2020-01-01",None)["status"],"BLOCKED_NO_APPROVED_RELEASE")

class LedgerIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        raw=self.root/"data/raw";case_dir=raw/"sample_cases";case_dir.mkdir(parents=True)
        self.policy=raw/"commercial_source_policy.csv";self.set_policy("APPROVED")
        self.texts={"DOC_OLD":"Synthetic fixture, not a real judgment.\nFable v. Parable\nDate of decision: 2010-01-01\n12. Only the fictional rule.",
                    "DOC_NEW":"Synthetic fixture, not a real judgment.\nStory v. Example\nDate of decision: 2018-01-01\nWe distinguish Fable v. Parable."}
        rec=[];proof=[]
        for did,text in self.texts.items():
            p=case_dir/(did+".pdf")
            with fitz.open() as pdf:
                pdf.new_page().insert_text((50,50),text);pdf.save(p)
            rec.append(dict(document_id=did,source="local",document_type="judgment",title=did,court="Fictional",year="2018",file_name=p.name,file_path="",url=""))
            proof.append(dict(document_id=did,sha256=sha_file(p),source_observed_at="2000-01-01T00:00:00+00:00",acquired_at="2000-01-01T00:00:00+00:00",evidence_ref="ISOLATED TEST ONLY",reviewer="fixture",real_document="true"))
        m=raw/"manifest.csv";e=raw/"evidence.csv";atomic_csv(m,list(rec[0]),rec);atomic_csv(e,list(proof[0]),proof)
        with redirect_stdout(io.StringIO()):self.rid=create_release(self.root,milestone(self.root,m,e,"research",True),"research")["release_id"]
        self.ctx=ReleaseEvidence(self.root,"research")
    def set_policy(self,status):
        atomic_csv(self.policy,"source status scopes allowed_hosts evidence reviewed_on expires_on".split(),
                   [dict(source="local",status=status,scopes="research",allowed_hosts="",evidence="TEST ONLY",reviewed_on="2000-01-01",expires_on="")])
    def span(self,did,txt):
        native=self.ctx.native(did,0);a=native.index(txt);return evidence(did,self.ctx.members[did]["record"]["expected_sha256"],0,native,a,a+len(txt))
    def reviews(self):
        rows=[]
        for did in self.texts:
            native=self.ctx.native(did,0);d=parse_dates(native)[0]
            rows.append(dict(kind="DATE",reviewer="fixture",evidence_ref="TEST ONLY",evidence=self.span(did,d["text"]),date_kind="DECISION",precision="EXACT",date_value=d["date_value"]))
        text="We distinguish Fable v. Parable."
        def nested(t):a=text.index(t);return dict(start_char=a,end_char=a+len(t),text=t)
        rows.append(dict(kind="TREATMENT",reviewer="fixture",evidence_ref="TEST ONLY",identity_review_ref="TEST ONLY",evidence=self.span("DOC_NEW",text),
            target_evidence=self.span("DOC_OLD","Fable v. Parable"),proposition_evidence=self.span("DOC_OLD","12. Only the fictional rule."),
            citation_span=nested("Fable v. Parable"),predicate_span=nested("distinguish"),actor="COURT",treatment="DISTINGUISHED",polarity="AFFIRMED",treatment_scope="PROPOSITION",referenced_paragraph="12"))
        return rows
    def test_append_dedup_and_reopen(self):
        rows=self.reviews();self.assertEqual(append(self.root,self.ctx,rows)["inserted"],3)
        self.assertEqual(append(self.root,self.ctx,rows)["duplicates"],3)
        out=load(self.root,ReleaseEvidence(self.root,"research"));self.assertEqual(len(out),3)
        today=datetime.now(timezone.utc).date().isoformat()
        r=run_snapshot(self.root,"research",None,"2019-01-01",today);self.assertEqual(r["observations"],1);self.assertEqual(r["legal_state_updates"],0)
    def test_immutable_db(self):
        append(self.root,self.ctx,self.reviews())
        with closing(connect(self.root)) as c:
            with self.assertRaisesRegex(sqlite3.IntegrityError,"immutable_observation"):c.execute("DELETE FROM observations")
    def test_source_tamper_rejects_batch(self):
        rows=self.reviews();rows[-1]["evidence"]["text"]="different"
        with self.assertRaisesRegex(ValueError,"native_evidence_mismatch"):append(self.root,self.ctx,rows)
        self.assertEqual(load(self.root,self.ctx),[])
    def test_policy_revoked(self):
        append(self.root,self.ctx,self.reviews());self.set_policy("DENIED")
        with self.assertRaisesRegex(ValueError,"source_not_approved"):ReleaseEvidence(self.root,"research",self.rid)
    def test_wrong_release_scope(self):
        with self.assertRaisesRegex(ValueError,"release_missing_or_wrong_scope"):ReleaseEvidence(self.root,"commercial",self.rid)
    def test_candidate_bridge(self):
        r=treatment_candidates(self.root,"research",None,"DOC_NEW",0);self.assertGreater(r["candidates"],0);self.assertEqual(r["legal_state_updates"],0)
    def test_date_candidates_not_reviewed(self):
        f=self.root/"legacy.jsonl";f.write_text(json.dumps({"document_id":"DOC_NEW","decision_date":"2018-01-01","date_source":"document_text"})+"\n")
        r=date_audit(self.root,f,"research");self.assertEqual(r["header_candidates"],2);self.assertEqual(r["accepted_dates"],0)
    def test_ledger_detects_payload_tamper(self):
        append(self.root,self.ctx,self.reviews())
        with closing(connect(self.root)) as c,c:
            c.execute("DROP TRIGGER observation_no_update");c.execute("UPDATE observations SET payload='{}'")
        with self.assertRaisesRegex(ValueError,"ledger_integrity_failure"):load(self.root,self.ctx)
if __name__=="__main__":unittest.main()
