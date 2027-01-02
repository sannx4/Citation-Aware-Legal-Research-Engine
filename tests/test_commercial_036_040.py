"""Synthetic isolation tests; no source approvals or actual cases added."""
import json,tempfile,unittest,io
from contextlib import redirect_stdout
from pathlib import Path
import fitz
from src.citations.commercial_corpus_links import catalog,resolve,alias_graph,summary,authority,court_name
from src.citations.commercial_treatment_scope import analyze,quote_depth
from src.citations.commercial_treatment_gold import validate,baseline,candidate,evaluate
from src.citations.commercial_treatment_ops import links,benchmark
from src.citations.commercial_annotation import read_jsonl
from src.citations.commercial_span_detector import sha
from src.processing.commercial_evidence import version_id
from src.ingestion.commercial_intake import atomic_csv,sha_file
from src.ingestion.commercial_release import milestone,create_release
ROOT=Path(__file__).resolve().parents[1]
GOLD=ROOT/"tests/fixtures/commercial_036_040/treatment_gold.jsonl"
def row(cid="CASE_X",name="Fable v. Parable",reps=None,**kw):
    return dict(case_id=cid,canonical_name=name,reporter_citations=reps or [],needs_review=False)|kw
def doc(did="DOC_A",reps=None,name="fable v parable"):
    return dict(document_id=did,document_version_id="version_"+did,normalized_title=name,reporters=reps or [],
                identity_evidence=[{"reporter":r,"reviewer":"fixture","evidence_ref":"TEST ONLY"} for r in reps or []])
class LinkingTests(unittest.TestCase):
    def test_title_only(self):
        a=resolve([row()],[doc()])[0];self.assertEqual(a["reason"],"title_only");self.assertIsNone(a["target_document_id"])
    def test_title_collision(self):
        a=resolve([row()],[doc(),doc("DOC_B")])[0];self.assertEqual(a["reason"],"ambiguous_title")
    def test_exact(self):
        a=resolve([row(reps=["(2020) 2 SCC 123"])],[doc(reps=["(2020) 2 SCC 123"])])[0]
        self.assertEqual(a["target_document_id"],"DOC_A");self.assertEqual(a["status"],"EXACT_REVIEWED_IDENTIFIER")
    def test_conflicting_reporter(self):
        a=resolve([row(reps=["(2020) 2 SCC 123"])],[doc(reps=["(2020) 2 SCC 123"]),doc("DOC_B",["(2020) 2 SCC 123"])])[0]
        self.assertEqual(a["reason"],"reporter_conflict");self.assertIsNone(a["target_document_id"])
    def test_different_reporter_alternative(self):
        a=resolve([row(reps=["AIR 2020 SC 100","AIR 2020 SC 101"])],[doc(reps=["AIR 2020 SC 100"])])[0]
        self.assertEqual(a["reason"],"unverified_reporter_alternative")
    def test_name_disagreement(self):
        a=resolve([row(name="Story v. Example",reps=["AIR 2020 SC 100"])],[doc(reps=["AIR 2020 SC 100"])])[0]
        self.assertEqual(a["reason"],"reporter_name_disagreement")
    def test_legacy_needs_review(self):
        a=resolve([row(reps=["AIR 2020 SC 100"],needs_review=True)],[doc(reps=["AIR 2020 SC 100"])])[0]
        self.assertIsNone(a["target_document_id"])
    def test_explicit_review(self):
        r=row();d=doc();m=dict(case_id=r["case_id"],authority_sha256=authority(r)["authority_sha256"],
              document_id=d["document_id"],document_version_id=d["document_version_id"],reviewer="reviewer",evidence_ref="TEST ONLY")
        self.assertEqual(resolve([r],[d],[m])[0]["status"],"REVIEWER_ATTESTED_LINK")
        m["document_version_id"]="old"
        with self.assertRaisesRegex(ValueError,"stale_manual_link"):resolve([r],[d],[m])
    def test_manual_conflict(self):
        r=row(reps=["AIR 2020 SC 100"]);a=doc(reps=["AIR 2020 SC 100"]);b=doc("DOC_B")
        m=dict(case_id=r["case_id"],authority_sha256=authority(r)["authority_sha256"],document_id=b["document_id"],document_version_id=b["document_version_id"],reviewer="reviewer",evidence_ref="TEST ONLY")
        self.assertIsNone(resolve([r],[a,b],[m])[0]["target_document_id"])
    def test_alias_graph_evidence(self):
        reps=["AIR 2020 SC 100","(2020) 2 SCC 123"];g=alias_graph([row(reps=reps)],[doc(reps=reps)])
        self.assertEqual({e["status"] for e in g["edges"]},{"LEGACY_CO_OCCURRENCE_UNVERIFIED","REVIEWER_ATTESTED_EQUIVALENCE"})
        self.assertFalse(g["transitive_equivalence_inferred"])
    def test_alias_graph_conflict(self):
        g=alias_graph([], [doc(reps=["AIR 2020 SC 100","AIR 2020 SC 101"]),doc("DOC_B",["AIR 2020 SC 101","AIR 2020 SC 102"])])
        self.assertEqual({e["status"] for e in g["edges"]},{"REVIEW_CONFLICT"})
        self.assertNotIn(("AIR 2020 SC 100","AIR 2020 SC 102"),[(e["left"],e["right"]) for e in g["edges"]])
    def test_normalize_court_and_empty_metric(self):
        self.assertEqual(court_name("High Court of Delhi"),"Delhi High Court")
        self.assertIsNone(summary([])["local_match_rate"])
    def test_no_approved_release_legacy_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);file=root/"registry.jsonl";file.write_text(json.dumps(row())+"\n")
            before=sha_file(file);r=links(root,file,"research")
            self.assertEqual(r["status"],"BLOCKED");self.assertEqual(r["local_links"],0);self.assertEqual(sha_file(file),before)
    def test_real_path_catalog_and_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);raw=root/"data/raw";cases=raw/"sample_cases";cases.mkdir(parents=True)
            pdfpath=cases/"DOC_A.pdf"
            with fitz.open() as pdf:
                pdf.new_page().insert_text((40,50),"Synthetic fixture only\nAIR 2020 SC 100\nMentions AIR 2020 SC 999 in discussion.")
                pdf.save(pdfpath)
            h=sha_file(pdfpath)
            policy=raw/"commercial_source_policy.csv"
            atomic_csv(policy,"source status scopes allowed_hosts evidence reviewed_on expires_on".split(),
                       [dict(source="local",status="APPROVED",scopes="research",allowed_hosts="",evidence="TEST ONLY",reviewed_on="2000-01-01",expires_on="")])
            record=dict(document_id="DOC_A",source="local",document_type="judgment",title="Fable v. Parable",court="Fictional",year="2017",file_name=pdfpath.name,file_path="",url="")
            proof=dict(document_id="DOC_A",sha256=h,source_observed_at="2000-01-01T00:00:00+00:00",acquired_at="2000-01-01T00:00:00+00:00",evidence_ref="TEST ONLY",reviewer="fixture",real_document="true")
            m=raw/"manifest.csv";e=raw/"evidence.csv";atomic_csv(m,list(record),[record]);atomic_csv(e,list(proof),[proof])
            with redirect_stdout(io.StringIO()):create_release(root,milestone(root,m,e,"research",True),"research")
            rid,docs=catalog(root,"research",[])
            self.assertEqual(docs[0]["reporters"],[]);self.assertIsNone(docs[0]["decision_year"])
            self.assertEqual(len(docs[0]["header_candidates"]),2)
            candidate=docs[0]["header_candidates"][0]
            review={**candidate,"kind":"SELF_REPORTER","reviewer":"fixture","evidence_ref":"TEST ONLY"}
            _,docs=catalog(root,"research",[review]);self.assertEqual(docs[0]["reporters"],["AIR 2020 SC 100"])
            self.assertEqual(resolve([row(reps=["AIR 2020 SC 999"])],docs)[0]["reason"],"title_only")
            review["text"]="AIR 2020 SC 999"
            with self.assertRaisesRegex(ValueError,"identity_evidence_mismatch"):catalog(root,"research",[review])
            atomic_csv(policy,"source status scopes allowed_hosts evidence reviewed_on expires_on".split(),
                       [dict(source="local",status="DENIED",scopes="research",allowed_hosts="",evidence="TEST ONLY",reviewed_on="2000-01-01",expires_on="")])
            with self.assertRaisesRegex(ValueError,"source_not_approved"):catalog(root,"research",[])

class TreatmentTests(unittest.TestCase):
    def one(self,t):return analyze(t)[0]
    def test_follow_and_offsets(self):
        t="We follow Fable v. Parable, AIR 2020 SC 100."
        r=self.one(t);self.assertEqual(r["treatment"],"FOLLOWED");self.assertTrue(r["is_judicial_treatment"])
        self.assertEqual(t[r["predicate_start"]:r["predicate_end"]],"follow")
        self.assertEqual(t[r["target_start"]:r["target_end"]],r["target_text"])
        self.assertFalse(r["eligible_for_temporal_update"]);self.assertIsNone(r["target_case_id"])
    def test_negated(self):
        r=self.one("We do not follow Fable v. Parable.");self.assertEqual(r["polarity"],"NEGATED");self.assertFalse(r["is_judicial_treatment"])
    def test_modal(self):
        r=self.one("We may follow Fable v. Parable.");self.assertEqual(r["polarity"],"CONDITIONAL");self.assertFalse(r["is_judicial_treatment"])
    def test_false_evidence_reliance(self):
        self.assertFalse(self.one("We find that statements in Fable v. Parable cannot be relied upon as evidence.")["is_judicial_treatment"])
    def test_party(self):
        r=self.one("Counsel relied upon Fable v. Parable.");self.assertEqual(r["actor"],"PARTY");self.assertEqual(r["treatment"],"RELIED_ON")
        self.assertFalse(r["is_judicial_treatment"])
    def test_embedded_party(self):
        r=self.one("Counsel submits that we follow Fable v. Parable.");self.assertEqual(r["actor"],"PARTY");self.assertFalse(r["is_judicial_treatment"])
    def test_inherited_party(self):
        r=self.one("Counsel submits the following:\n\nWe follow Fable v. Parable.");self.assertFalse(r["is_judicial_treatment"])
    def test_nested_quote(self):
        r=self.one("The High Court said: “We said ‘We follow Fable v. Parable.’”")
        self.assertEqual(r["actor"],"QUOTED_AUTHORITY");self.assertFalse(r["is_judicial_treatment"])
    def test_unclosed_quote(self):
        r=self.one("The High Court said: “We follow Fable v. Parable.")
        self.assertEqual(r["actor"],"QUOTED_AUTHORITY")
    def test_reported_history(self):
        r=self.one("The trial court followed Fable v. Parable.");self.assertEqual(r["actor"],"QUOTED_AUTHORITY");self.assertFalse(r["is_judicial_treatment"])
    def test_historical_passive(self):
        r=self.one("We find that Fable v. Parable was followed.");self.assertFalse(r["is_judicial_treatment"])
    def test_target_local(self):
        rows=analyze("We follow Fable v. Parable; we distinguish Story v. Example.")
        self.assertEqual([r["treatment"] for r in rows],["FOLLOWED","DISTINGUISHED"])
    def test_ambiguous_targets(self):
        rows=analyze("We follow Fable v. Parable and Story v. Example.")
        self.assertTrue(rows);self.assertFalse(any(r["is_judicial_treatment"] for r in rows))
    def test_section_transition(self):
        rows=analyze("Arguments\nCounsel relies on Fable v. Parable.\n\nReasoning\nWe follow Story v. Example.")
        self.assertEqual([r["actor"] for r in rows],["PARTY","COURT"])
    def test_gold_and_benchmark(self):
        rows=read_jsonl(GOLD);v=validate(rows,True)
        self.assertEqual(v["splits"],{"train":2,"dev":5,"test":18})
        old=evaluate(rows,baseline,"test");new=evaluate(rows,candidate,"test")
        self.assertGreater(new["joint"]["f1"],old["joint"]["f1"]);self.assertEqual(new["unsafe_judicial_predictions"],0)
        self.assertGreater(new["joint"]["f1"],.85)
    def test_real_review_required(self):
        rows=read_jsonl(GOLD);rows[0]["synthetic"]=False
        with self.assertRaisesRegex(ValueError,"gold_provenance_required"):validate(rows[:1],False)
    def test_invalid_predicate(self):
        rows=read_jsonl(GOLD);rows[0]["events"][0]["predicate"]="changed"
        with self.assertRaisesRegex(ValueError,"invalid_gold_predicate"):validate(rows,True)
    def test_split_leakage(self):
        rows=read_jsonl(GOLD);rows[2]["family_id"]=rows[0]["family_id"]
        with self.assertRaisesRegex(ValueError,"treatment_gold_split_leakage"):validate(rows,True)
    def test_benchmark_writes(self):
        with tempfile.TemporaryDirectory() as td:
            r=benchmark(Path(td),GOLD,split="test")
            self.assertFalse(r["independent_holdout_verified"]);self.assertTrue((Path(r["output"])/"report.json").is_file())
if __name__=="__main__":unittest.main()
