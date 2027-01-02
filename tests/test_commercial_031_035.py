"""Synthetic regression checks; no independent legal corpus claims."""
import copy,json,tempfile,unittest
from pathlib import Path
from src.citations.commercial_span_detector import detect,group_mentions,reporter_hits,normalized_reporter,sha,sentence_spans
from src.citations.commercial_annotation import read_jsonl,validate_dataset,validate_spans,agreement,evaluate,baseline_predict
from src.citations.commercial_shortforms import resolve_shortforms
from src.citations.commercial_identity import audit_groups,pair_report,normalize_name
from src.citations.commercial_citations import gold_workbench,short_demo,identity_demo,legacy_audit
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"tests/fixtures/commercial_031_035"
class CitationIntelligenceTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.rows=read_jsonl(FIX/"citation_gold.jsonl")
    def spans(self,t):return [r["text"] for r in detect(t)]
    def groups(self,t):return group_mentions(t,detect(t))
    def refs(self,t):return resolve_shortforms(t,self.groups(t))
    def test_gold_partition_contract(self):
        self.assertEqual(validate_dataset(self.rows),{"train":2,"dev":8,"test":14})
        self.assertEqual(agreement(self.rows)["status"],"PENDING_TWO_REAL_REVIEWERS")
    def test_duplicate_family_leakage(self):
        self.rows[2]["family_id"]=self.rows[0]["family_id"]
        with self.assertRaisesRegex(ValueError,"split_leakage"):validate_dataset(self.rows)
    def test_hash_mismatch(self):
        self.rows[0]["text"]+=" extra"
        with self.assertRaisesRegex(ValueError,"invalid_gold_document"):validate_dataset(self.rows)
    def test_invalid_gold_offset(self):
        self.rows[0]["spans"][0]["start_char"]+=1
        with self.assertRaisesRegex(ValueError,"invalid_gold_span"):validate_dataset(self.rows)
    def test_target_evidence_required(self):
        d=self.rows[0];d["spans"][0]["target_case_id"]="some-id"
        with self.assertRaisesRegex(ValueError,"target_requires_evidence"):validate_spans(d["text"],d["spans"])
    def test_strong_proposition_required(self):
        d=self.rows[0];d["spans"][0]["treatment"]="FOLLOWED";d["spans"][0]["actor"]="COURT"
        with self.assertRaisesRegex(ValueError,"strong_treatment_requires_proposition"):validate_spans(d["text"],d["spans"])
    def test_real_review_gate(self):
        d=copy.deepcopy(self.rows[0]);d.update(synthetic=False,source_ref="fixture",pdf_sha256="0"*64,document_version_id="x",page_index=0)
        with self.assertRaisesRegex(ValueError,"two_distinct_reviewers_required"):validate_dataset([d],False)
    def test_reviewer_disagreement(self):
        d=copy.deepcopy(self.rows[0]);d["reviews"]=[{"reviewer":"fixture-a","spans":d["spans"]},{"reviewer":"fixture-b","spans":[]}]
        r=agreement([d]);self.assertEqual(r["disagreements"][0]["common"],0)
        self.assertEqual(len(r["disagreements"][0]["reviewer_1_only"]),2)
    def test_case_left_and_right_repair(self):
        t="Recently a learned Judge in Example Board v. Sample Company in view thereof held thus."
        self.assertEqual(self.spans(t),["Example Board v. Sample Company"])
    def test_initials_and_abbreviation(self):
        self.assertEqual(self.spans("Alpha Ltd. v. G.K. Example, AIR 2020 SC 19."),
                         ["Alpha Ltd. v. G.K. Example","AIR 2020 SC 19"])
    def test_keep_court_of_name(self):
        self.assertEqual(self.spans("Supreme Court of India v. Sample Respondent."),["Supreme Court of India v. Sample Respondent"])
    def test_footnote_suffix(self):
        s=detect("State of Example v. Mock Person9, (2020) 2 SCC 10.")
        self.assertEqual(s[0]["text"],"State of Example v. Mock Person");self.assertTrue(s[0]["footnote_adjacent"])
    def test_line_wrap(self):
        t="In Sample\nFoundation v. Fictional\nCouncil, AIR 2010 SC 12."
        self.assertEqual(self.spans(t),["Sample\nFoundation v. Fictional\nCouncil","AIR 2010 SC 12"])
        for s in detect(t):self.assertEqual(t[s["start_char"]:s["end_char"]],s["text"])
    def test_sentence_native_offsets(self):
        t="Alpha Ltd. v. Beta Co., AIR 2020 SC 4. Next. A short sentence."
        rows=sentence_spans(t);self.assertEqual(len(rows),3)
        self.assertEqual(rows[0]["text"],"Alpha Ltd. v. Beta Co., AIR 2020 SC 4.")
        self.assertEqual(rows[1]["text"],"Next.")
        for x in rows:self.assertEqual(x["text"],t[x["start_char"]:x["end_char"]])
    def test_short_sentence_retained(self):
        self.assertEqual(self.spans("AIR 2020 SC 5."),["AIR 2020 SC 5"])
    def test_ocr_reporter_no_digits_invented(self):
        self.assertEqual(self.spans("(2020) 3 S C C 123"),["(2020) 3 S C C 123"])
        self.assertEqual(self.spans("(2020) 3 SCC 12O"),[])
    def test_duplicate_occurrences_preserved(self):
        t="AIR 2020 SC 10. AIR 2020 SC 10."
        spans=detect(t);self.assertEqual(len(spans),2);self.assertNotEqual(spans[0]["span_id"],spans[1]["span_id"])
    def test_multi_case_grouping(self):
        t="Fable v. Story, (2020) 3 SCC 1 : AIR 2020 SC 3; Alpha v. Beta, AIR 2021 SC 4."
        g=self.groups(t);self.assertEqual(len(g),2);self.assertEqual(len(g[0]["reporters"]),2);self.assertEqual(len(g[1]["reporters"]),1)
    def test_standalone_reporters_not_merged(self):
        self.assertEqual(len(self.groups("AIR 2020 SC 3, AIR 2021 SC 4.")),2)
    def test_lookalike(self):
        self.assertEqual(self.spans("Section 302, 2023-04-01, 2020 SC 22, A v. B."),[])
    def test_strict_gold_dev(self):
        self.assertEqual(evaluate(self.rows,detect,"dev")["overall"]["fn"],0)
    def test_strict_gold_test_partition(self):
        r=evaluate(self.rows,detect,"test");self.assertEqual(r["overall"],{"tp":22,"fp":0,"fn":0,"precision":1.0,"recall":1.0,"f1":1.0})
    def test_baseline_available_and_counted(self):
        r=evaluate(self.rows,baseline_predict,"test")
        self.assertEqual(r["overall"]["tp"]+r["overall"]["fn"],22)
    def test_unaligned_prediction_counted(self):
        r=evaluate([self.rows[0]],lambda t:[{"kind":"CASE_NAME","start_char":None,"end_char":None,"text":"fake"}],"train")
        self.assertEqual(r["overall"]["fp"],1);self.assertEqual(r["overall"]["fn"],2)
    def test_shortform_unique(self):
        r=self.refs("Alpha v. Beta, (2021) 3 SCC 7. Ibid.")
        self.assertEqual(r[0]["status"],"ANTECEDENT_CANDIDATE");self.assertIsNone(r[0]["target_case_id"])
    def test_shortform_ambiguous(self):
        self.assertEqual(self.refs("Alpha v. Beta; Gamma v. Delta. Supra.")[0]["reason"],"ambiguous_antecedents")
    def test_shortform_paragraph(self):
        self.assertEqual(self.refs("Alpha v. Beta.\n\nIbid.")[0]["status"],"ABSTAIN")
    def test_shortform_quotes(self):
        for t in ('Alpha v. Beta. “Ibid.”','“Alpha v. Beta.” Ibid.','"Alpha v. Beta. Ibid.'):
            self.assertEqual(self.refs(t)[0]["status"],"ABSTAIN")
    def test_identity_no_name_only_merge(self):
        r=audit_groups([dict(group_id="1",case_name="Alpha v. Beta",reporters=[]),dict(group_id="2",case_name="Alpha v Beta",reporters=[])])
        self.assertTrue(all(x["cluster_id"] is None for x in r))
    def test_identity_normalized_reporter(self):
        r=audit_groups([dict(group_id="A",case_name="Alpha v. Beta",reporters=["(1992) Supp. (1) SCC 335"]),dict(group_id="B",case_name="Alpha v Beta",reporters=["1992 Supp (1) SCC 335"])])
        self.assertEqual(r[0]["cluster_id"],r[1]["cluster_id"]);self.assertIsNone(r[0]["target_case_id"])
    def test_identity_conflict(self):
        r=audit_groups([dict(group_id="A",case_name="Alpha v. Beta",reporters=["AIR 2020 SC 4"]),dict(group_id="B",case_name="Different v. Case",reporters=["AIR 2020 SC 4"])])
        self.assertTrue(all(x["status"]=="REVIEW_CONFLICT" for x in r))
    def test_identity_no_transitive_merge(self):
        g=[dict(group_id="A",case_name="Alpha v. Beta",reporters=["AIR 2020 SC 4","(2020) 1 SCC 23"]),dict(group_id="B",case_name=None,reporters=["AIR 2020 SC 4"])]
        self.assertTrue(all(x["cluster_id"] is None for x in audit_groups(g)))
    def test_identity_review_requires_evidence(self):
        g=[dict(group_id="A",case_name="Alpha v. Beta",reporters=["AIR 2020 SC 4"])]
        with self.assertRaisesRegex(ValueError,"identity_review_evidence_required"):audit_groups(g,{"A":{"target_case_id":"x"}})
    def test_identity_explicit_review_does_not_propagate(self):
        g=[dict(group_id="A",case_name="Alpha v. Beta",reporters=["AIR 2020 SC 4"]),dict(group_id="B",case_name=None,reporters=["AIR 2020 SC 4"])]
        r=audit_groups(g,{"A":{"target_case_id":"x","reviewer":"fixture","evidence_ref":"fixture","reporters":["AIR 2020 SC 4"]}})
        self.assertEqual(r[0]["target_case_id"],"x");self.assertIsNone(r[1]["target_case_id"])
    def test_identity_benchmark_abstains(self):
        d=json.loads((FIX/"identity_gold.json").read_text());r=pair_report(audit_groups(d["groups"]),d["pairs"])
        self.assertEqual(r["false_merge"],0);self.assertEqual(r["missed_merge"],2)
    def test_workbench_writes_report(self):
        r=gold_workbench(self.root,FIX/"citation_gold.jsonl")
        self.assertTrue((Path(r["output"])/"span_benchmark.json").is_file());self.assertFalse(r["independent_holdout_verified"])
    def test_legacy_audit_unchanged(self):
        p=self.root/"legacy.jsonl";p.write_text(json.dumps({"case_id":"CASE_X","canonical_name":"Alpha v. Beta","reporter_citations":["AIR 2020 SC 4"],"needs_review":False})+"\n",encoding="utf-8")
        before=p.read_bytes();r=legacy_audit(self.root,p)
        self.assertEqual(r["input_authorities"],1);self.assertEqual(r["verified_target_case_ids"],0);self.assertEqual(p.read_bytes(),before)
if __name__=="__main__":unittest.main()
