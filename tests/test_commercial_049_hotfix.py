"""Regression protection for repeated structural headings and legal identity collisions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from argparse import Namespace
import json
import fitz
from src.ingestion.commercial_intake import sha_file
from src.statutes.commercial_statute_audit import partition_candidates, evaluate, sample
from src.statutes.commercial_statute_ops import run

def row(pid,kind,number,line=1,**kw):
    return {"statute_id":"CONST_INDIA_1950","provision_id":pid,"provision_type":kind,
            "number":number,"source_start_line":line,"source_end_line":line,
            "title":None,"text":"Fixture", "parent_provision_id":None,**kw}

class ParserIdentityHotfix(TestCase):
    def setUp(self):
        self.chapters=[row("CONST_INDIA_1950_CHAPTER_I","CHAPTER","I",12),
                       row("CONST_INDIA_1950_CHAPTER_I","CHAPTER","I",200)]
        self.article=row("CONST_INDIA_1950_ARTICLE_21","ARTICLE","21",100)
    def test_repeated_chapter_does_not_abort_no_gold_audit(self):
        rows=self.chapters+[self.article]
        r=evaluate(None,rows,[])
        self.assertEqual(r["status"],"BLOCKED_NO_GOLD_LABELS")
        self.assertEqual(r["identity_issue_counts"],{"STRUCTURAL_ID_COLLISION":1})
        self.assertEqual(r["structural_nodes"],2)
        self.assertEqual(r["eligible_legal_nodes"],1)
        self.assertEqual([x["source_start_line"] for x in r["identity_issues"][0]["occurrences"]],[12,200])
        self.assertIsNone(r["sample_identity_precision"])
    def test_structure_excluded_from_sample(self):
        self.assertEqual([x["provision_id"] for x in sample(self.chapters+[self.article])],[self.article["provision_id"]])
    def test_duplicate_legal_not_silently_merged(self):
        child=row("CHILD","CLAUSE","a",21)
        p=partition_candidates([child,{**child,"source_start_line":22},self.article])
        self.assertEqual(p["identity_issue_counts"],{"LEGAL_OR_MIXED_ID_COLLISION":1})
        self.assertEqual(p["ambiguous_legal_nodes"],2)
        self.assertEqual(p["eligible"],[self.article])
    def test_same_unit_different_ids_is_still_ambiguous(self):
        p=partition_candidates([self.article,{**self.article,"provision_id":"DIFFERENT"}])
        self.assertEqual(p["identity_issue_counts"],{"DUPLICATE_LEGAL_UNIT_KEY":1})
        self.assertEqual(p["eligible"],[])
    def test_mixed_collision_and_unknown_type(self):
        p=partition_candidates([self.article,{**self.article,"provision_type":"CHAPTER"},row("X","UNRECOGNIZED","x")])
        self.assertEqual(p["ambiguous_legal_nodes"],1)
        self.assertEqual(p["unclassified_nodes"],1)
        self.assertEqual(p["eligible"],[])
        self.assertEqual(p["identity_issue_counts"],{"LEGAL_OR_MIXED_ID_COLLISION":1,"UNCLASSIFIED_NODE_TYPE":1})
    def test_gold_cannot_choose_ambiguous_id(self):
        gold={"statute_id":"CONST_INDIA_1950","candidate_id":self.article["provision_id"],
              "reviewer":"fixture","evidence_ref":"fixture","independent_reference":"fixture",
              "synthetic":False,"expected_present":True,"provision_type":"ARTICLE","number":"21"}
        with self.assertRaisesRegex(ValueError,"ambiguous_gold_candidate"):
            evaluate(None,[self.article,self.article], [gold])
    def test_cli_writes_report_and_collision_ledger_readonly(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);raw=root/"data/raw/statutes";raw.mkdir(parents=True)
            processed=root/"data/processed";processed.mkdir(parents=True)
            pdf=raw/"fixture.pdf"
            with fitz.open() as doc:
                doc.new_page().insert_text((40,40),"Synthetic fixture only");doc.save(pdf)
            (raw/"statute_manifest.csv").write_text("statute_id,file_name,source_url\nCONST_INDIA_1950,fixture.pdf,\n",encoding="utf-8")
            (processed/"statute_documents.jsonl").write_text(json.dumps({"statute_id":"CONST_INDIA_1950","file_name":"fixture.pdf","sha256":sha_file(pdf)})+"\n",encoding="utf-8")
            parsed=processed/"statute_provisions.jsonl"
            parsed.write_text("".join(json.dumps(r)+"\n" for r in self.chapters+[self.article]),encoding="utf-8")
            before=sha_file(parsed)
            r=run(root,Namespace(command="parser-qa",gold=None,per_group=4,edition_reviews=None))
            self.assertEqual(r["status"],"BLOCKED_NO_GOLD_LABELS")
            self.assertEqual(r["sample_count"],1)
            ledger=Path(r["output"])/"parser_identity_issues.jsonl"
            self.assertEqual(json.loads(ledger.read_text())["occurrence_count"],2)
            self.assertEqual(sha_file(parsed),before)
