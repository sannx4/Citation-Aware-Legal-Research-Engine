"""Synthetic acceptance and integration tests; real legal labels are not included."""
from __future__ import annotations
import json,shutil,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import fitz
from src.ingestion.commercial_page_ocr import OCRConfig,extract_pdf,parse_tsv,read_pdf
from src.ingestion.ocr_extract import ocr_pdf
from src.ingestion.ocr_detect import detect_ocr_need
from src.processing.commercial_layout import extract_layout
from src.processing.commercial_document_ops import analyze_pdf,synthetic_fixture,run_export
from src.preprocessing.commercial_cleanup import cleanup_pages,map_span
from src.preprocessing.commercial_segmentation import sections,role_segments,evaluate
from src.preprocessing.commercial_entities import entities
from src.preprocessing.legal_cleaner import safe_clean_text
from src.preprocessing.section_segmenter import segment_sections
from src.preprocessing.rhetorical_role_segmenter import build_role_segments
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"tests/fixtures/commercial_021_025"
TSV="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t10\t10\t30\t20\t94\tTEST\n"
class DocumentQualityTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.tmp=Path(t.name)
        self.pdf=self.tmp/"fixture.pdf";synthetic_fixture(self.pdf)
    def test_page_selective_ocr(self):
        calls=[]
        def engine(png,cfg):calls.append(png);return TSV
        rows=extract_pdf(self.pdf,engine=engine)
        self.assertEqual(len(calls),1);self.assertEqual(len(rows),4)
        self.assertEqual(rows[-1]["status"],"OCR_CANDIDATE");self.assertEqual(rows[-1]["ocr_text"],"TEST")
        self.assertEqual(rows[-1]["ocr_confidence"],.94)
        self.assertTrue(rows[-1]["raster"]["raster_sha256"])
        self.assertTrue(rows[-1]["needs_review"]);self.assertEqual(rows[-1]["native_text"],"")
        self.assertTrue(all(r["canonical_text"]==r["native_text"] for r in rows))
    def test_ocr_timeout_isolated(self):
        def engine(*_):raise subprocess.TimeoutExpired("tesseract",1)
        rows=extract_pdf(self.pdf,engine=engine)
        self.assertEqual(rows[-1]["status"],"OCR_TIMEOUT");self.assertEqual(rows[0]["status"],"NATIVE_UNCHANGED")
    def test_missing_engine(self):
        def engine(*_):raise FileNotFoundError("missing binary")
        self.assertEqual(extract_pdf(self.pdf,engine=engine)[-1]["status"],"OCR_FAILED")
    def test_ocr_limit(self):
        rows=extract_pdf(self.pdf,OCRConfig(max_ocr_pages=0))
        self.assertEqual(rows[-1]["status"],"OCR_LIMIT_REVIEW")
    def test_disabled_no_engine(self):
        def bad(*_):raise AssertionError("engine called")
        self.assertEqual(extract_pdf(self.pdf,engine=bad,enable_ocr=False)[-1]["status"],"OCR_DISABLED")
    def test_pixel_limit(self):
        rows=extract_pdf(self.pdf,OCRConfig(max_pixels=100_000),engine=lambda *_:TSV)
        self.assertEqual(rows[-1]["status"],"OCR_FAILED");self.assertEqual(rows[-1]["error"],"raster_pixel_limit")
    def test_invalid_config(self):
        for k in [{"dpi":999},{"languages":"eng;cmd"},{"timeout_seconds":0}]:
            with self.assertRaises(ValueError):OCRConfig(**k)
    def test_hash_check(self):
        with self.assertRaises(ValueError):read_pdf(self.pdf,"0"*64)
    def test_tsv_error(self):
        with self.assertRaises(ValueError):parse_tsv("invalid")
    def test_tsv_low_confidence(self):
        self.assertEqual(extract_pdf(self.pdf,engine=lambda *_:TSV.replace("94\tTEST","25\tTEST"))[-1]["status"],"OCR_LOW_CONFIDENCE")
    def test_legacy_ocr_detection(self):
        r=detect_ocr_need(self.pdf);self.assertEqual(r["ocr_needed"],"yes");self.assertEqual(len(r["page_results"]),4)
        text,pages=ocr_pdf(self.pdf,enable_ocr=False)
        self.assertIn("SYNTHETIC TRAINING HEADER",text);self.assertEqual(pages[-1]["status"],"OCR_DISABLED")
    def test_two_column_order_and_native_mapping(self):
        with fitz.open() as d:
            p=d.new_page(width=600,height=800)
            p.insert_text((340,100),"RIGHT ONE")
            p.insert_text((40,100),"LEFT ONE")
            p.insert_text((340,160),"RIGHT TWO")
            p.insert_text((40,160),"LEFT TWO")
            native=p.get_text("text");l=extract_layout(p,native,False)
        byid={b["block_id"]:b for b in l["blocks"]}
        texts=[byid[i]["text"] for i in l["reading_order"]]
        self.assertEqual(texts,["LEFT ONE","LEFT TWO","RIGHT ONE","RIGHT TWO"])
        self.assertEqual(l["reading_order_method"],"TWO_COLUMN_HEURISTIC")
        for b in l["blocks"]:
            a,z=b["native_offsets"];self.assertEqual(native[a:z],b["text"])
            self.assertGreater(b["bbox"][2],b["bbox"][0])
    def test_cleanup_mapping_and_repeated_body(self):
        pages=[dict(page_number=i+1,native_text="REPEATED HEADER CITATION v. X\nBody repeated statement\n1. Footnote candidate\nPage "+str(i+1)+" of 3\n") for i in range(3)]
        c=cleanup_pages(pages)
        for row in c:
            self.assertNotIn("REPEATED HEADER",row["clean_text"])
            self.assertIn("Body repeated statement",row["clean_text"])
            self.assertIn("Footnote candidate",row["clean_text"])
            self.assertNotIn("Page ",row["clean_text"])
            m=map_span(row,0,len(row["clean_text"]))
            self.assertEqual("".join(row["raw_text"][p["raw_start"]:p["raw_end"]] for p in m),row["clean_text"])
    def test_cleanup_with_no_recurrence(self):
        pages=[dict(page_number=1,native_text="One line\nRepeated\nRepeated\nRepeated\nLast line\n")]
        row=cleanup_pages(pages)[0];self.assertEqual(row["raw_text"],row["clean_text"])
        self.assertEqual(safe_clean_text(pages[0]["native_text"]),pages[0]["native_text"])
    def test_segmentation_exact_offsets(self):
        t="Preamble\n\nFacts\n  A sample fact.  \n\nOrder\n  The appeal is dismissed.  "
        for r in segment_sections(t):self.assertEqual(t[r["start_char"]:r["end_char"]],r["section_text"])
        self.assertEqual(sections(t)[0]["section_type"],"UNKNOWN")
    def test_party_scope_not_court(self):
        t="Submissions\nCounsel for the respondent submitted the claim.\n\nWe find the appeal valid.\n\nReasoning\nWe find no reason."
        r=role_segments(t);self.assertEqual([x["actor"] for x in r],["PARTY","PARTY","COURT"])
    def test_quote_multiline_not_court(self):
        t="Reasoning\nThe Supreme Court held:\n\n“ We hold the claim valid.\n\nWe find the facts proved. ”"
        self.assertTrue(all(r["actor"]!="COURT" for r in role_segments(t)))
    def test_legacy_roles_offsets(self):
        t="Submissions\nLearned counsel submitted that the appeal should succeed.\n\nWe hold the claim valid."
        sec=[{**r,"section_id":str(i),"case_id":"A"} for i,r in enumerate(segment_sections(t))]
        result=build_role_segments(sec)
        self.assertTrue(result)
        for r in result:
            self.assertEqual(t[r["start_char"]:r["end_char"]],r["text"]);self.assertEqual(r["actor"],"PARTY")
    def test_segmentation_gold_report(self):
        rows=[json.loads(l) for l in (FIX/"segmentation_gold.jsonl").read_text(encoding="utf-8").splitlines()]
        r=evaluate(rows)
        self.assertEqual(r["documents"],4);self.assertEqual(r["gold_spans"],19)
        self.assertEqual(r["party_or_quote_as_court_violations"],0)
        self.assertLess(r["actor_exact_accuracy"],1) # Known missed phrasings remain visible.
        self.assertGreater(r["actor_exact_accuracy"],.8)
    def test_entities_spans_and_ambiguity(self):
        t="IN THE HIGH COURT OF FICTIONAL STATE\nW.P. No. 42/2020\nCORAM: JUSTICE SAMPLE PERSON\nSample Party ... Petitioner\nSection 10 of IPC"
        rows=entities(t,1);types={e["type"] for e in rows}
        self.assertTrue({"COURT","CASE_NUMBER","BENCH","JUDGE","PARTY","STATUTE","PROVISION_REFERENCE"}<=types)
        for e in rows:
            self.assertEqual(t[e["start_char"]:e["end_char"]],e["text"])
            self.assertIsNone(e["resolved_id"])
        self.assertTrue(any(e["type"]=="STATUTE" and e["status"]=="AMBIGUOUS_REVIEW" for e in rows))
    def test_integrated_pipeline(self):
        d=analyze_pdf(self.pdf,"SYNTH_TEST",OCRConfig(),synthetic=True,engine=lambda *_:TSV)
        self.assertEqual(d["dataset"],"SYNTHETIC_FIXTURE");self.assertEqual(len(d["cleanup"]),4)
        self.assertFalse(d["publication_authorized"])
        self.assertTrue(all(p["canonical_text"]==p["native_text"] for p in d["pages"]))
        self.assertTrue(any(e["overlaps_excluded_text"] for e in d["entities"]) or d["entities"])
    def test_export_denied_before_analysis(self):
        with patch("src.processing.commercial_document_ops.validate_export",side_effect=ValueError("source_not_approved")),patch("src.processing.commercial_document_ops.analyze_pdf") as proc:
            with self.assertRaises(ValueError):run_export(self.tmp,"A",OCRConfig(),1)
            proc.assert_not_called()
    @unittest.skipUnless(shutil.which("tesseract"),"optional local Tesseract not installed")
    def test_actual_tesseract_synthetic_scan(self):
        # Some machines install the binary without English language files.
        result=subprocess.run(["tesseract","--list-langs"],capture_output=True,text=True,timeout=10)
        if "eng" not in result.stdout.splitlines():self.skipTest("English OCR model not installed")
        rows=extract_pdf(self.pdf)
        self.assertIn("SYNTHETIC",rows[-1]["ocr_text"] or "")
        self.assertIn(rows[-1]["status"],{"OCR_CANDIDATE","OCR_LOW_CONFIDENCE"})
        self.assertEqual(rows[-1]["canonical_text"],"")
if __name__=="__main__":unittest.main()
