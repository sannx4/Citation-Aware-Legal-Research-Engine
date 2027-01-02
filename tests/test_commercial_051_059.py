from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sqlite3
import csv
import io
from contextlib import redirect_stdout
from unittest.mock import Mock
import unittest

from src.ingestion.commercial_intake import sha_file
from src.statutes.commercial_provision_resolution import Hierarchy,traverse
from src.statutes.commercial_statute_history import Store,key
from src.statutes.commercial_statute_history_demo import Fixture,REVIEW,hierarchy_fixture,demo
from src.statutes.commercial_statute_comparison import (compare,crosswalk_candidates,mapping_report,transition_query,PAIRS,interpretation)
from src.statutes.commercial_statute_history_ops import main
from src.statutes.commercial_statute_linker import link_text,provision_index


class HierarchyTests(unittest.TestCase):
    def setUp(self):
        self.h=hierarchy_fixture()
    def links(self,t,h=None,within=None):
        return (h or self.h).link(t,"SYNTH","C",within)
    def test_nested_exact_spans(self):
        text="Section 8 (2)(a) of IPC."
        r=self.links(text)[0]
        self.assertEqual(r["status"],"EXACT_LOCAL_NESTED_MATCH")
        self.assertEqual(r["candidate_provision_id"],"p8_2a")
        self.assertEqual([x["number"] for x in r["requested_hierarchy"]],["2","A"])
        for x in r["requested_hierarchy"]:
            self.assertEqual(text[x["start_char"]:x["end_char"]],x["text"])
        self.assertEqual(text[r["start_char"]:r["end_char"]],r["text"])
        self.assertFalse(r["publication_allowed"])
    def test_missing_child_retains_deepest(self):
        r=self.links("Section 8(2)(b) IPC")[0]
        self.assertEqual(r["status"],"PARTIAL_MISSING_CHILD")
        self.assertEqual(r["candidate_provision_id"],"p8_2")
        self.assertFalse(r["complete_match"])
    def test_named_explanation(self):
        t="Explanation I to Section 8 of IPC"
        r=self.links(t)[0]
        self.assertEqual(r["candidate_provision_id"],"p8_exp")
        self.assertEqual(r["reference_text"],"Explanation I to Section 8")
    def test_proviso_ordinal(self):
        r=self.links("first proviso to Section 8 of IPC")[0]
        self.assertEqual(r["candidate_provision_id"],"p8_prov")
    def test_suffix_explanation(self):
        self.assertEqual(self.links("Section 8, Explanation I of IPC")[0]["candidate_provision_id"],"p8_exp")
    def test_explicit_chain(self):
        r=self.links("clause (a) of sub-section (2) of Section 8 of IPC")[0]
        self.assertEqual(r["candidate_provision_id"],"p8_2a")
        self.assertEqual([x["kind"] for x in r["requested_hierarchy"]],["SUBSECTION","CLAUSE"])
    def test_ambiguous_child(self):
        row=dict(self.h.eligible["p8_2"],provision_id="duplicate_2")
        h=Hierarchy([*self.h.rows,row])
        r=self.links("Section 8(2) IPC",h)[0]
        self.assertEqual(r["status"],"PARTIAL_AMBIGUOUS_CHILD")
        self.assertEqual(r["candidate_provision_id"],"p8")
        self.assertEqual(len(r["rejected_candidate_ids"]),2)
    def test_duplicate_parent(self):
        row=dict(self.h.eligible["p8"],provision_id="duplicate_8")
        h=Hierarchy([*self.h.rows,row])
        self.assertEqual(self.links("Section 8(2) IPC",h)[0]["status"],"UNRESOLVED_DUPLICATE_PARENT")
    def test_child_review_flag(self):
        rows=[dict(r,needs_review=True) if r["provision_id"]=="p8_2" else r for r in self.h.rows]
        self.assertEqual(self.links("Section 8(2) IPC",Hierarchy(rows))[0]["status"],"PARTIAL_CHILD_REVIEW")
    def test_wrong_ancestor_no_jump(self):
        self.assertEqual(self.links("Section 9(2)(a) IPC")[0]["status"],"PARTIAL_MISSING_CHILD")
    def test_untyped_numeric_clause_ambiguity(self):
        row=dict(self.h.eligible["p8_2"],provision_id="clause2",provision_type="CLAUSE")
        self.assertEqual(self.links("Section 8(2) IPC",Hierarchy([*self.h.rows,row]))[0]["status"],"PARTIAL_AMBIGUOUS_CHILD")
    def test_unnumbered_proviso_ambiguity(self):
        row=dict(self.h.eligible["p8_prov"],provision_id="another",number="2")
        self.assertEqual(self.links("proviso to Section 8 IPC",Hierarchy([*self.h.rows,row]))[0]["status"],"PARTIAL_AMBIGUOUS_CHILD")
    def test_cycles_and_orphans(self):
        row=dict(self.h.eligible["p8_2"],parent_provision_id="p8_2a")
        h=Hierarchy([r for r in self.h.rows if r["provision_id"]!="p8_2"]+[row])
        self.assertIsNone(h.identity(row))
        self.assertIsNone(h.identity(h.eligible["p8_2a"]))
    def test_no_implicit_cross_sentence(self):
        self.assertEqual(self.links("IPC. Section 8(2)")[0]["status"],"UNRESOLVED_NO_EXPLICIT_ACT")
        self.assertEqual(self.links("Section 8(2) of IPC or BNS")[0]["status"],"UNRESOLVED_AMBIGUOUS_ACT")
    def test_unsupported_suffix_partial(self):
        r=self.links("IPC Section 8(2)(x-y)")[0]
        self.assertFalse(r["complete_match"])
    def test_within_act_explicit_only(self):
        self.assertTrue(self.links("Section 8 of this Act",within="IPC_1860")[0]["complete_match"])
        self.assertFalse(self.links("Section 8",within="IPC_1860")[0]["complete_match"])
        self.assertFalse(self.links("Section 8 of Foreign Act",within="IPC_1860")[0]["complete_match"])
    def test_graph_edges_versions_and_cycle(self):
        edges=list(self.h.graph())
        start=self.h.identity(self.h.eligible["p8"])["candidate_version_id"]
        out=traverse(edges,start)
        self.assertEqual(len(out["visited"]),2)
        self.assertFalse(out["truncated"])
        self.assertTrue(traverse(edges,start,max_nodes=1)["truncated"])
        self.assertTrue(all(e["source"]["candidate_version_id"] and not e["publication_allowed"] for e in edges))
    def test_legacy_linker_preserved(self):
        row=link_text("Section 8(2) IPC","X","Y",provision_index(self.h.rows))[0]
        self.assertEqual(row["status"],"PARTIAL_PARENT_ONLY")
    def test_duplicate_chunks(self):
        c={"document_id":"SYNTH","chunk_id":"C","text":"Section 8 IPC"}
        with self.assertRaisesRegex(ValueError,"duplicate_chunk_id"):
            list(self.h.link_chunks([c,c]))
    def test_candidate_id_changes_with_body(self):
        old=self.h.identity(self.h.eligible["p8"])
        rows=[dict(r,text="Different body.") if r["provision_id"]=="p8" else r for r in self.h.rows]
        h=Hierarchy(rows,self.h.editions.values())
        self.assertNotEqual(old["candidate_version_id"],h.identity(h.eligible["p8"])["candidate_version_id"])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f=Fixture(self.tmp.name)
        self.p=self.f.pair()
        self.s=self.f.store
    def left(self,cutoff,knowledge="2006-01-03"):
        return self.s.as_of(self.p["left_key"],cutoff,knowledge)
    def test_exact_before_after_and_repeal(self):
        self.assertEqual(self.left("2000-01-01")["version"]["record_id"],self.p["v1"]["record_id"])
        self.assertEqual(self.left("2001-01-01")["version"]["record_id"],self.p["v2"]["record_id"])
        self.assertEqual(self.left("2003-01-01")["status"],"UNKNOWN")
    def test_no_future_knowledge(self):
        self.assertEqual(self.left("2000-06-01","2005-01-01")["status"],"UNKNOWN")
        self.assertEqual(self.left("2007-01-01")["reason"],"AS_OF_AFTER_KNOWLEDGE")
    def test_open_horizon(self):
        self.assertEqual(self.s.as_of(self.p["right_key"],"2006-01-01","2006-01-03")["status"],"UNKNOWN")
    def test_idempotency_and_immutable_sql(self):
        self.assertEqual(self.s.add("CROSSWALK",[self.p["mapping_req"]])[0]["record_id"],self.p["mapping"]["record_id"])
        self.assertEqual(len(self.s.list("CROSSWALK")),1)
        with closing(self.s.connect()) as c:
            with self.assertRaises(sqlite3.IntegrityError):c.execute("DELETE FROM records")
            with self.assertRaises(sqlite3.IntegrityError):c.execute("UPDATE records SET payload='{}'")
    def test_date_evidence_mismatch_and_rollback(self):
        req={**REVIEW,"statute_id":"IPC_1860","target_key":self.p["left_key"],"action":"COMMENCEMENT",
             "action_evidence":self.f.span("oldA","Commencement on 2000-01-01"),"date_precision":"EXACT",
             "date_value":"2001-01-01","date_evidence":self.f.span("oldA","2000-01-01"),"observed_change":"fixture"}
        with self.assertRaisesRegex(ValueError,"date_value_not_in_evidence"):
            self.s.add("EVENT",[req])
        self.assertEqual(len(self.s.list("EVENT")),4)
    def test_unknown_event_blocks(self):
        self.f.event("IPC_1860",self.p["left_key"],"COMMENCEMENT","changedA","Substitution on 2001-01-01",None,precision="UNKNOWN")
        self.assertEqual(self.left("2002-01-01")["reason"],"UNRECONCILED_AMENDMENT_EVENTS")
    def test_year_boundary_abstains(self):
        k="IPC_1860:SECTION:70"
        e=self.f.event("IPC_1860",k,"COMMENCEMENT","oldA","Commencement on 2000-01-01","2000",precision="YEAR")
        self.f.version(k,self.p["old_span"],e)
        self.assertEqual(self.s.as_of(k,"2000-02-01","2006-01-03")["status"],"UNKNOWN")
        self.assertEqual(self.s.as_of(k,"2001-01-01","2006-01-03")["status"],"KNOWN_REVIEWER_ATTESTED_TEXT_VERSION")
    def test_unknown_start_end(self):
        k="IPC_1860:SECTION:71"
        e=self.f.event("IPC_1860",k,"COMMENCEMENT","oldA","Commencement on 2000-01-01",None,precision="UNKNOWN")
        self.f.version(k,self.p["old_span"],e,end_kind="UNKNOWN")
        self.assertEqual(self.s.as_of(k,"2002-01-01","2006-01-03")["status"],"UNKNOWN")
        self.assertIn("UNCERTAIN_INTERVAL",{x["type"] for x in self.s.interval_qa()["issues"]})
    def test_overlapping_versions(self):
        self.f.version(self.p["left_key"],self.p["old_span"],self.p["start"],self.p["sub"],review_ref="second conflicting attestation")
        self.assertEqual(self.left("2000-07-01")["status"],"UNKNOWN")
        self.assertIn("OVERLAP",{x["type"] for x in self.s.interval_qa()["issues"]})
    def test_gap_detected(self):
        k="IPC_1860:SECTION:72"
        e1=self.f.event("IPC_1860",k,"COMMENCEMENT","oldA","Commencement on 2000-01-01","2000-01-01")
        e2=self.f.event("IPC_1860",k,"COMMENCEMENT","changedA","Substitution on 2001-01-01","2001-01-01")
        self.f.version(k,self.p["old_span"],e1,coverage="2000-06-01")
        self.f.version(k,self.p["changed_span"],e2)
        self.assertIn("GAP",{x["type"] for x in self.s.interval_qa()["issues"]})
    def test_invalid_interval(self):
        self.f.source("IPC_1860","invalid_end",["Repeal on 2000-01-01"])
        end=self.f.event("IPC_1860",None,"REPEAL","invalid_end","Repeal on 2000-01-01","2000-01-01")
        with self.assertRaisesRegex(ValueError,"invalid_effective_interval"):
            self.f.version(self.p["left_key"],self.p["old_span"],self.p["start"],end)
    def test_tampered_body_span(self):
        ev={**self.p["old_span"],"text":"tampered"}
        with self.assertRaisesRegex(ValueError,"source_span_mismatch"):
            self.f.version(self.p["left_key"],ev,self.p["start"],self.p["sub"])
    def test_tampered_archive(self):
        h=self.p["old_span"]["pdf_sha256"]
        self.s._asset(h).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError,"source_pdf_hash_mismatch"):
            self.left("2000-01-02")
        self.assertIn("EVIDENCE_INTEGRITY_FAILURE",{x["type"] for x in self.s.interval_qa()["issues"]})
    def test_preserve_old_version_after_source_replacement(self):
        (Path(self.tmp.name)/"data/raw/statutes/oldA.pdf").write_bytes(b"new local file")
        self.assertEqual(self.left("2000-01-02")["version"]["body"],self.p["old_span"]["text"])
    def test_wrong_target_event(self):
        with self.assertRaisesRegex(ValueError,"invalid_version_start_event"):
            self.f.version("IPC_1860:SECTION:73",self.p["old_span"],self.p["start"])
    def test_substitution_requires_both_versions(self):
        with self.assertRaisesRegex(ValueError,"substitution_requires_old_and_new_text"):
            self.f.event("IPC_1860",self.p["left_key"],"SUBSTITUTION","changedA","Substitution on 2001-01-01","2001-01-01",after=[self.p["changed_span"]])
    def test_synthetic_isolated(self):
        real=Store(self.tmp.name)
        self.assertEqual(real.list("VERSION"),[])
        self.assertEqual(real.interval_qa()["status"],"BLOCKED_NO_REVIEWED_VERSIONS")
    def test_transition_missing_fact_dates(self):
        r=transition_query(self.s,"IPC_1860","BNS_2023",{"event_date":"2002-01-01"},"2006-01-03")
        self.assertEqual(r["records"][0]["state"],"MISSING_FACT_DATES")
        self.assertIsNone(r["records"][0]["applicable_statute_id"])
    def test_transition_complete_dates_still_review(self):
        r=transition_query(self.s,"IPC_1860","BNS_2023",{"event_date":"2002-01-01","proceeding_start_date":"2004-01-01"},"2006-01-03")
        self.assertEqual(r["records"][0]["state"],"FACT_DATES_PRESENT_REVIEW_REQUIRED")
        self.assertFalse(r["automatic_substitution"])
    def test_transition_invalid_fact_date(self):
        with self.assertRaises(ValueError):
            transition_query(self.s,"IPC_1860","BNS_2023",{"event_date":"2002-02-30"},"2006-01-03")
    def test_parent_amendment_blocks_child_history(self):
        k=self.p["left_key"]+"/SUBSECTION:2"
        e=self.f.event("IPC_1860",k,"COMMENCEMENT","oldA","Commencement on 2000-01-01","2000-01-01")
        self.f.version(k,self.p["old_span"],e)
        self.assertEqual(self.s.as_of(k,"2002-01-01","2006-01-03")["status"],"UNKNOWN")
    def test_key_normalization(self):
        self.assertEqual(key("IEA_1872:SECTION:4a/EXPLANATION:II"),"EVIDENCE_ACT_1872:SECTION:4A/EXPLANATION:2")
        with self.assertRaises(ValueError):key("IPC_1860:ARTICLE:4")


class CrosswalkTests(unittest.TestCase):
    setUp=HistoryTests.setUp
    def test_candidate_has_no_equivalence(self):
        h=hierarchy_fixture()
        groups=list(crosswalk_candidates(h,PAIRS[0]))
        pairs=[x for g in groups for x in g["candidates"]]
        self.assertTrue(pairs)
        self.assertTrue(all(x["relation"]=="UNASSESSED" and not x["automatic_replacement"] for x in pairs))
    def test_gold_edition_binding(self):
        groups=list(crosswalk_candidates(hierarchy_fixture(),PAIRS[0]))
        r=mapping_report(self.s,groups)
        self.assertEqual(r["key_only_candidate_hits"],1)
        self.assertEqual(r["retrieved_gold_pairs"],0)
        h=hierarchy_fixture(self.f.docs["changedA"][0],self.f.docs["newA"][0])
        r=mapping_report(self.s,list(crosswalk_candidates(h,PAIRS[0])))
        self.assertEqual(r["reviewed_positive_pair_recall"],1)
        self.assertIsNone(r["precision"])
    def test_all_three_pairs_reviewed_fixtures(self):
        for n,pair in enumerate(PAIRS[1:],1):
            p=self.f.pair(*pair,suffix=str(n))
            self.assertEqual((p["mapping"]["old_statute_id"],p["mapping"]["new_statute_id"]),pair)
        self.assertEqual(len(self.s.list("CROSSWALK")),3)
    def test_exact_requires_reviewed_rationale(self):
        req={**self.p["mapping_req"],"relation":"EXACT"}
        with self.assertRaisesRegex(ValueError,"required_equivalence_rationale"):
            self.s.add("CROSSWALK",[req])
        req["equivalence_rationale"]="Fictional attested equivalence for test"
        m=self.s.add("CROSSWALK",[req])[0]
        self.assertFalse(m["wording_identical"])
        self.assertFalse(m["automatic_replacement"])
    def test_split_cardinality(self):
        with self.assertRaisesRegex(ValueError,"crosswalk_cardinality_mismatch"):
            self.s.add("CROSSWALK",[{**self.p["mapping_req"],"relation":"SPLIT"}])
    def test_split_multiple_targets(self):
        k="BNS_2023:SECTION:10"
        self.f.source("BNS_2023","split",["Commencement on 2003-01-01","10. Fictional receipt retention."])
        ev=self.f.span("split","10. Fictional receipt retention.")
        start=self.f.event("BNS_2023",k,"COMMENCEMENT","split","Commencement on 2003-01-01","2003-01-01")
        v=self.f.version(k,ev,start)
        req={**self.p["mapping_req"],"relation":"SPLIT",
             "new_version_ids":[self.p["v3"]["record_id"],v["record_id"]],"new_evidence":[self.p["new_span"],ev]}
        self.assertEqual(len(self.s.add("CROSSWALK",[req])[0]["new_keys"]),2)
    def test_non_equivalent_distinct_label(self):
        m=self.s.add("CROSSWALK",[{**self.p["mapping_req"],"relation":"NON_EQUIVALENT"}])[0]
        self.assertEqual(m["relation"],"NON_EQUIVALENT")
        self.assertFalse(m["automatic_replacement"])
    def test_wrong_edition_evidence(self):
        with self.assertRaisesRegex(ValueError,"mapping_span_not_in_version"):
            self.s.add("CROSSWALK",[{**self.p["mapping_req"],"old_evidence":[self.p["old_span"]]}])
    def test_gold_requires_independent_reviewer(self):
        g={**REVIEW,"mapping_id":self.p["mapping"]["record_id"],"verdict":"CONFIRMED","independent_reference":"fixture","review_notes":"fixture"}
        with self.assertRaisesRegex(ValueError,"independent_gold_review_required"):
            self.s.add("GOLD",[g])
    def test_gold_conflict_excluded(self):
        g={"reviewer":"Third reviewer","review_ref":"fixture","reviewed_on":"2006-01-03","mapping_id":self.p["mapping"]["record_id"],"verdict":"DISPUTED","independent_reference":"fixture","review_notes":"fixture"}
        self.s.add("GOLD",[g])
        r=mapping_report(self.s,[])
        self.assertEqual(r["conflicting_gold_mappings"],1)
        self.assertIsNone(r["reviewed_positive_pair_recall"])
    def test_comparison_diff_and_unknown(self):
        r=compare(self.s,self.p["left_key"],self.p["right_key"],"2002-01-01","2004-01-01","2006-01-03")
        self.assertEqual(r["status"],"REVIEWED_TEXT_COMPARISON_ONLY")
        self.assertTrue(r["textual_differences"]["unified_diff"])
        self.assertEqual(len(r["reviewed_mapping_observations"]),1)
        self.assertEqual(r["interpretation_links"]["left"]["observations"],[])
        self.assertEqual(r["legal_applicability"],"NOT_DETERMINED")
        bad=compare(self.s,self.p["left_key"],self.p["right_key"],"2004-01-01","2004-01-01","2006-01-03")
        self.assertIsNone(bad["textual_differences"])
    def test_interpretation_needs_real_release(self):
        with self.assertRaisesRegex(ValueError,"synthetic_judgment_import_not_supported"):
            self.s.add("INTERPRETATION",[{**REVIEW,"version_id":self.p["v2"]["record_id"]}])
    def test_compare_mapping_conflict(self):
        self.s.add("CROSSWALK",[{**self.p["mapping_req"],"relation":"NON_EQUIVALENT"}])
        r=compare(self.s,self.p["left_key"],self.p["right_key"],"2002-01-01","2004-01-01","2006-01-03")
        self.assertTrue(r["mapping_relation_conflict"])


class InterpretationContractTests(unittest.TestCase):
    def test_exact_reviewed_decision_evidence(self):
        # Unit-test boundary only: no real judgment/source acceptance.
        store=Mock();store.synthetic=False;store.root=Path(".")
        store.version_checked.return_value={"record_id":"v","available_on":"2006-01-01"}
        store._put.side_effect=lambda kind,payload,conn:payload
        ev={"document_version_id":"fake-version","document_id":"fake","text":"Fictional decision interpretation."}
        date_ev={"document_version_id":"fake-version","document_id":"fake","text":"Date of decision: 2004-01-01"}
        ctx=Mock();ctx.verify.side_effect=lambda x:x
        ctx.availability.return_value="2005-01-01T00:00:00+00:00"
        req={**REVIEW,"version_id":"v","scope":"research","release_id":"fixture",
             "interpretation_evidence":ev,"decision_date_evidence":date_ev,"decision_date":"2004-01-01",
             "proposition_scope":"fixture only","observed_interpretation":"fixture observation","actor":"COURT"}
        with patch("src.statutes.commercial_statute_comparison.ReleaseEvidence",return_value=ctx):
            out=interpretation(store,req,None)
            self.assertEqual(out["judicial_effect"],"NOT_ADJUDICATED")
            ctx.check.assert_called_once()
            with self.assertRaisesRegex(ValueError,"decision_date_evidence_required"):
                interpretation(store,{**req,"decision_date":"2004-01-02"},None)

class LocalCommandTests(unittest.TestCase):
    def test_local_candidate_commands_preserve_artifacts(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); f=Fixture(root);h=hierarchy_fixture()
            docs=[]
            manifest=[]
            for statute_id,n in (("IPC_1860","local_old"),("BNS_2023","local_new")):
                f.source(statute_id,n,["Fictional edition."])
                docs.append({"statute_id":statute_id,"file_name":n+".pdf","sha256":f.docs[n][0]})
                manifest.append({"statute_id":statute_id,"file_name":n+".pdf","source_url":"https://example.invalid/"+n})
            data=root/"data/processed"
            data.mkdir(parents=True,exist_ok=True)
            def dump(name,rows):
                path=data/name
                path.write_text("".join(json.dumps(x)+"\n" for x in rows),encoding="utf-8")
                return path
            paths=[dump("statute_documents.jsonl",docs),dump("statute_provisions.jsonl",h.rows),
                   dump("legal_chunks.jsonl",[{"document_id":"SYNTH","chunk_id":"X","text":"Section 8(2)(a) IPC"}])]
            m=root/"data/raw/statutes/statute_manifest.csv"
            with m.open("w",newline="",encoding="utf-8") as out:
                w=csv.DictWriter(out,fieldnames=list(manifest[0]));w.writeheader();w.writerows(manifest)
            paths.append(m);before=[sha_file(x) for x in paths]
            for command in ["nested-qa","graph","crosswalk-candidates"]:
                stdout=io.StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main(["--root",tmp,command]),0)
                r=json.loads(stdout.getvalue())
                self.assertEqual(r["verified_legal_links"],0)
                self.assertFalse(r["publication_allowed"])
                self.assertTrue(Path(r["output"],"report.json").exists())
            self.assertEqual(before,[sha_file(x) for x in paths])

class DemoTests(unittest.TestCase):
    def test_demo(self):
        r=demo()
        self.assertEqual(r["immutable_versions"],3)
        self.assertEqual(r["cycle_safe_visited"],2)
        self.assertEqual(r["real_reviewed_sources_added"],0)
        self.assertFalse(r["publication_allowed"])
    def test_empty_history_cli(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(main(["--root",tmp,"history-qa"]),0)
            self.assertEqual(main(["--root",tmp,"as-of","--provision-key","IPC_1860:SECTION:8","--as-of","2001-01-01","--knowledge-as-of","2006-01-01"]),0)

if __name__=="__main__":
    unittest.main()
