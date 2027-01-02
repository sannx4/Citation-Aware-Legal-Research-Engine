"""Day 060: reproducible, non-publishing Phase 2 release gate.

Uses the installed legacy QA CLIs; all new outputs stay in an immutable run folder.
Local candidate labels and review references are not independent legal approval.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]

BASELINE = {"tests_run": 304, "tests_passed": 303, "tests_skipped": 1,
            "ambiguous_events": 38, "flagged_authorities": 3, "exact_nested": 46,
            "statute_editions": 8, "verified_legal_links": 0,
            "provenance": "user_reported_day_059_and_earlier_resolver_runs"}
EXPECTED_STATUTES = {"CONST_INDIA_1950", "IPC_1860", "EVIDENCE_ACT_1872", "CRPC_1973",
                     "IT_ACT_2000", "BNS_2023", "BNSS_2023", "BSA_2023"}
INPUTS = (
    "data/raw/manifest_deduped.csv", "data/raw/corpus_registry.csv",
    "data/raw/commercial_source_policy.csv", "data/raw/source_inventory.csv",
    "data/raw/statutes/statute_manifest.csv",
    "data/processed/legal_chunks.jsonl", "data/processed/judgment_dates.jsonl",
    "data/processed/citation_treatments.jsonl",
    "data/processed/citation_treatments_resolved.jsonl",
    "data/processed/canonical_citation_registry.jsonl",
    "data/processed/authority_temporal_status.jsonl",
    "data/processed/authority_treatment_timeline.jsonl",
    "data/processed/statute_documents.jsonl", "data/processed/statute_provisions.jsonl",
    "data/processed/commercial/statute_history/history.sqlite3",
    "data/processed/commercial/intake.sqlite3",
    "data/processed/commercial/releases/releases.sqlite3",
    "data/processed/commercial/temporal_intelligence/observation_ledger.sqlite3",
)
# Commands with actual source inputs. Never rerun destructive ingestion/parsing.
COMMANDS = (
    ("legacy-identity", "src.citations.commercial_citations", ("legacy-audit",)),
    ("date-audit", "src.citations.commercial_temporal_ops", ("date-audit",)),
    ("corpus-links", "src.citations.commercial_treatment_ops", ("corpus-links",)),
    ("temporal-benchmark", "src.statutes.commercial_statute_ops", ("temporal-benchmark",)),
    ("edition-audit", "src.statutes.commercial_statute_ops", ("edition-audit",)),
    ("parser-qa", "src.statutes.commercial_statute_ops", ("parser-qa",)),
    ("link-qa", "src.statutes.commercial_statute_ops", ("link-qa",)),
    ("nested-qa", "src.statutes.commercial_statute_history_ops", ("nested-qa",)),
    ("graph", "src.statutes.commercial_statute_history_ops", ("graph",)),
    ("crosswalk-candidates", "src.statutes.commercial_statute_history_ops", ("crosswalk-candidates",)),
    ("history-qa", "src.statutes.commercial_statute_history_ops", ("history-qa",)),
)
EDITION_COMMANDS = {"edition-audit", "parser-qa", "link-qa", "nested-qa", "graph", "crosswalk-candidates"}

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def row_hash(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def freeze(root, extra=()):
    paths = {root / rel for rel in INPUTS}
    for folder, glob in (("data/raw/statutes", "*.pdf"),
                         ("data/processed/documents", "*.json"),
                         ("data/processed/commercial/statute_history/objects", "*.pdf"),
                         ("data/processed/commercial/objects", "**/*.pdf"),
                         ("data/processed/commercial/releases/manifests", "*.json"),
                         ("data/processed/commercial", "**/*.sqlite3-wal"),
                         ("src", "**/*.py"), ("tests", "**/test_commercial_*.py")):
        paths.update(x for x in (root / folder).glob(glob) if x.is_file())
    paths.update(extra)
    result = {}
    for path in sorted(paths, key=str):
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("input_path_outside_project")
        rel = resolved.relative_to(root).as_posix()
        result[rel] = {"exists": path.is_file(), "sha256": sha(path) if path.is_file() else None}
    return result

def read_rows(path):
    with path.open(encoding="utf-8-sig") as f:
        rows = [json.loads(x) for x in f if x.strip()]
    if any(not isinstance(r, dict) for r in rows):
        raise ValueError("expected_jsonl_objects")
    return rows

def save_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=True, allow_nan=False) + "\n", encoding="utf-8")

def parse_unittest(output, code):
    match = re.search(r"(?m)^Ran (\d+) tests? in ", output)
    final = re.findall(r"(?m)^(?:OK|FAILED)(?: \(([^\n]*)\))?\s*$", output)
    if not match or not final:
        return {"status": "UNPARSED", "run": None, "passed": None, "skipped": None, "returncode": code}
    n = int(match[1])
    counts = {k.strip(): int(v) for k, v in re.findall(r"([a-z ]+?)=(\d+)", final[-1])}
    failed = counts.get("failures", 0) + counts.get("errors", 0) + counts.get("unexpected successes", 0)
    skipped = counts.get("skipped", 0)
    expected = counts.get("expected failures", 0)
    return {"status": "PASS" if code == 0 and failed == 0 and n > 0 else "FAIL",
            "run": n, "passed": max(0, n-skipped-failed-expected), "skipped": skipped,
            "failures": failed, "expected_failures": expected, "returncode": code}

def last_object(output):
    # CLI stdout may contain notices before the final JSON; parse complete object only.
    decoder = json.JSONDecoder()
    for m in re.finditer(r"(?m)^\{", output):
        try:
            value, end = decoder.raw_decode(output[m.start():])
            if not output[m.start()+end:].strip() and isinstance(value, dict):
                return value
        except ValueError:
            pass
    raise ValueError("no_final_json_object")

def run_cmd(root, folder, label, args, timeout):
    command = [sys.executable, "-m", *args]
    try:
        p = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        out, err, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as exc:
        def decode(x):
            return x.decode("utf-8", "replace") if isinstance(x, bytes) else (x or "")
        out, err, code = decode(exc.stdout), decode(exc.stderr) + "\nTIMEOUT", 124
    except OSError:
        out, err, code = "", "PROCESS_START_FAILED", 125
    (folder / (label + ".stdout.log")).write_text(out, encoding="utf-8")
    (folder / (label + ".stderr.log")).write_text(err, encoding="utf-8")
    record = {"command": ["python", "-m", *args], "returncode": code,
              "stdout": label + ".stdout.log", "stderr": label + ".stderr.log"}
    if label == "regression":
        record["summary"] = parse_unittest(out + "\n" + err, code)
    else:
        try:
            record["result"] = last_object(out)
        except ValueError:
            record["result"] = None
    return record

def issue(kind, artifact, h, index, row, note, ids=None):
    obj = {"kind": kind, "artifact": artifact, "artifact_sha256": h, "row_index": index,
           "row_sha256": row_hash(row), "references": ids or {},
           "review_state": "PENDING_INDEPENDENT_REVIEW", "reviewer": None,
           "review_evidence_ref": None, "decision": None, "reason": note,
           "publication_allowed": False}
    return {"review_id": row_hash(obj), **obj}

def indexed_sample(rows, n):
    # Stable hash-stratified order independent of input order (index breaks ties).
    return sorted(enumerate(rows), key=lambda item: (row_hash(item[1]), item[0]))[:n]

def ambiguity_groups(rows, resolver):
    """Use the original resolver's exact grouping/classification, not a new guessed rule."""
    groups = resolver.group_citation_events(rows)
    found = []
    for group in groups.values():
        cases, reporters = set(), set()
        for r in group:
            c = str(r.get("citation_text", ""))
            key = resolver.mention_alias_key(c)
            if resolver.is_case_name(c):
                cases.add(key)
            elif resolver.is_reporter_citation(c):
                reporters.add(key)
        if len(cases) > 1 and reporters:
            found.append(group)
    return found

def command_output(root, record, expected_kind):
    result = record.get("result")
    if record.get("returncode") or not isinstance(result, dict) or not result.get("output"):
        return None
    p = Path(result["output"])
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    base = (root / "data/processed/commercial/statute_validation" / expected_kind).resolve()
    if not p.is_relative_to(base) or not p.is_dir():
        raise ValueError("unexpected_qa_output_path")
    return p

def collect_queue(root, records):
    items, counts, errors = [], {}, []
    def add(kind, path, rows, selection, note, id_fields=()):
        h = sha(path)
        rel = path.relative_to(root).as_posix()
        counts[kind] = {"population": len(rows), "queued": len(selection),
                        "reviewed": 0, "unreviewed_population": len(rows)}
        for idx, row in selection:
            items.append(issue(kind, rel, h, idx, row, note,
                               {k: row[k] for k in id_fields if k in row}))
    registry = root / "data/processed/canonical_citation_registry.jsonl"
    try:
        rows = read_rows(registry)
        flagged = [(i,r) for i,r in enumerate(rows) if r.get("needs_review") or not r.get("canonical_name")]
        unflagged = [(i,r) for i,r in enumerate(rows) if not r.get("needs_review") and r.get("canonical_name")]
        add("AUTHORITY_FLAGGED", registry, rows, flagged, "Review identity and reporter associations", ("case_id",))
        sample = sorted(unflagged, key=lambda x: row_hash(x[1]))[:12]
        add("AUTHORITY_UNFLAGGED_CONTROL", registry, rows, sample, "Check for false merge or missed review among unflagged rows", ("case_id",))
        counts["AUTHORITY_FLAGGED"]["eligible_stratum"] = len(flagged)
        counts["AUTHORITY_UNFLAGGED_CONTROL"]["eligible_stratum"] = len(unflagged)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        errors.append("authority_input:" + type(exc).__name__)
    source = root / "data/processed/citation_treatments.jsonl"
    try:
        from src.citations import citation_resolver as resolver
        rows = read_rows(source)
        groups = ambiguity_groups(rows, resolver)
        h = sha(source)
        index = {id(r): i for i,r in enumerate(rows)}
        counts["AMBIGUOUS_MULTI_CASE_EVENT"] = {"population": len(groups), "queued": len(groups),
                                               "reviewed": 0, "unreviewed_population": len(groups)}
        for group in groups:
            refs = {"document_id": group[0].get("document_id"), "member_row_indexes": [index[id(r)] for r in group],
                    "member_row_sha256": [row_hash(r) for r in group]}
            items.append(issue("AMBIGUOUS_MULTI_CASE_EVENT", source.relative_to(root).as_posix(),
                               h, None, {"members": refs["member_row_sha256"]},
                               "Multiple case aliases and reporter(s); independently disambiguate, do not merge", refs))
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        errors.append("ambiguity_adapter_unavailable:" + type(exc).__name__)
    # Independent review of treatment actor, uncertain date, and neutral control.
    for kind, name, predicate, limit in (
        ("TREATMENT_NON_NEUTRAL", "citation_treatments_resolved.jsonl",
         lambda r:r.get("treatment") not in (None, "REFERRED_TO", "UNKNOWN"), 24),
        ("TREATMENT_NEUTRAL_CONTROL", "citation_treatments_resolved.jsonl",
         lambda r:r.get("treatment") == "REFERRED_TO", 12),
        ("DATE_UNCERTAIN", "judgment_dates.jsonl",
         lambda r:r.get("needs_review") or r.get("date_source")=="source_url_filename" or not r.get("decision_date"), None)):
        path = root / "data/processed" / name
        try:
            rows = read_rows(path)
            eligible = [(i,r) for i,r in enumerate(rows) if predicate(r)]
            selected = sorted(eligible, key=lambda x:row_hash(x[1]))[:limit]
            add(kind, path, rows, selected, "Check exact native source, actor/date and scope independently", ("document_id","case_id"))
            counts[kind]["eligible_stratum"] = len(eligible)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(kind + ":" + type(exc).__name__)
    for kind, run, name, predicate, maximum, fields in (
        ("STATUTE_EDITION", "edition-audit", "statute_edition_registry.jsonl", lambda r: True, None, ("statute_id","pdf_sha256")),
        ("PARSER_SAMPLE", "parser-qa", "parser_review_sample.jsonl", lambda r:True, None, ("statute_id","provision_id")),
        ("EXACT_NESTED_CANDIDATE", "nested-qa", "nested_link_candidates.jsonl",
         lambda r:r.get("status")=="EXACT_LOCAL_NESTED_MATCH", None, ("mention_id","document_id","chunk_id","candidate_provision_id")),
        ("CROSSWALK_GROUP_SAMPLE", "crosswalk-candidates", "statute_crosswalk_candidates.jsonl",
         lambda r:bool(r.get("candidates")), 12, ("old_key",)),
    ):
        try:
            folder = command_output(root, records[run], run)
            if folder is None: raise ValueError("run_failed_or_no_output")
            path = folder/name
            rows = read_rows(path)
            eligible = [(i,r) for i,r in enumerate(rows) if predicate(r)]
            if kind == "CROSSWALK_GROUP_SAMPLE":
                strata = {}
                for i,r in eligible:
                    strata.setdefault(str(r.get("old_key","")).split(":")[0], []).append((i,r))
                selected = [x for key in sorted(strata) for x in sorted(strata[key],key=lambda q:row_hash(q[1]))[:4]]
            else:
                selected = sorted(eligible, key=lambda x:row_hash(x[1]))[:maximum]
            add(kind, path, rows, selected, "Candidate only; verify exact edition, source span and hierarchy/equivalence independently", fields)
            counts[kind]["eligible_stratum"] = len(eligible)
            if kind == "STATUTE_EDITION":
                counts[kind]["missing_expected_statutes"] = sorted(EXPECTED_STATUTES - {r.get("statute_id") for r in rows})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(kind + ":" + type(exc).__name__)
    return items, counts, errors

def gate(root, *, edition_reviews=None, parser_gold=None, temporal_gold=None, timeout=600):
    root = root.resolve()
    folder = root / "data/processed/commercial/phase2_gate" / uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    extras = [x.resolve() for x in (edition_reviews,parser_gold,temporal_gold) if x]
    before = freeze(root, extras)
    save_json(folder/"input_hashes_before.json", before)
    regression = run_cmd(root,folder,"regression",["unittest","discover","-s","tests","-p","test_commercial_*.py","-v"],timeout)
    records = {}
    for key,module,base in COMMANDS:
        args = [module,"--root",str(root),*base]
        if key in EDITION_COMMANDS and edition_reviews:
            args += ["--edition-reviews",str(edition_reviews.resolve())]
        if key == "parser-qa" and parser_gold:
            args += ["--gold",str(parser_gold.resolve())]
        if key == "temporal-benchmark" and temporal_gold:
            args += ["--gold",str(temporal_gold.resolve())]
        records[key] = run_cmd(root,folder,key,args,timeout)
    items, counts, errors = collect_queue(root, records)
    with (folder/"review_manifest.jsonl").open("w",encoding="utf-8") as f:
        for entry in items:
            f.write(json.dumps(entry, ensure_ascii=True, allow_nan=False)+"\n")
    after = freeze(root, extras)
    save_json(folder/"input_hashes_after.json", after)
    changed = sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k))
    failed = [key for key,row in records.items() if row["returncode"] or row["result"] is None]
    blockers = ["independent_legal_review_and_publication_authorization_not_established",
                "local_candidates_not_verified_legal_links"]
    if changed: blockers.append("frozen_input_changed_or_created")
    if failed: blockers.append("qa_command_failed")
    if errors: blockers.append("review_manifest_incomplete")
    if regression["summary"]["status"]!="PASS": blockers.append("regression_not_passed")
    if any(not before.get(k,{}).get("exists") for k in INPUTS if k.endswith(".jsonl")):
        blockers.append("required_artifacts_missing")
    # Even reviewed local inputs cannot certify legal release; keep zero.
    report = {"created_at":datetime.now(timezone.utc).isoformat(),
              "status":"BLOCKED_PHASE2_RELEASE", "publication_allowed":False, "verified_legal_links":0,
              "baseline_reported":BASELINE, "rerun_regression":regression, "qa_commands":records,
              "review_counts":counts,"review_manifest_rows":len(items),"independently_reviewed_in_this_run":0,
              "legal_accuracy_metrics":None, "review_errors":errors, "changed_inputs":changed,
              "failed_qa_commands":failed,"blockers":blockers,
              "output":str(folder)}
    save_json(folder/"report.json",report)
    md = ["# Day 060 — Phase 2 release decision","",
          "**BLOCKED — no commercial publication.**","",
          "Previously reported baseline: 303 passed, one optional skip, 304 total.",
          "Actual rerun: " + json.dumps(regression["summary"]),"",
          "Verified legal links: 0. Independently reviewed during run: 0. Legal accuracy: not measured.","",
          "| Queue | Population | Queued | Independently reviewed |","|---|---:|---:|---:|"]
    for k,c in counts.items():
        md.append(f"| {k} | {c['population']} | {c['queued']} | {c['reviewed']} |")
    md += ["","## Blockers",*["- "+b for b in blockers],"","## QA commands"]
    md += [f"- {k}: returncode={v['returncode']}" for k,v in records.items()]
    md += ["","Review manifest contains pointers/hashes, not adjudications. Check native source evidence and reviewer independence before authorized release.",
           "Both input hash manifests and command logs accompany this report. Keep local private evidence out of Git."]
    (folder/"phase2_release_report.md").write_text("\n".join(md)+"\n",encoding="utf-8")
    return report

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--edition-reviews",type=Path);p.add_argument("--parser-gold",type=Path)
    p.add_argument("--temporal-gold",type=Path);p.add_argument("--timeout",type=int,default=600)
    a=p.parse_args(argv)
    if not 1<=a.timeout<=3600: p.error("timeout must be 1..3600 seconds")
    try:
        r=gate(a.root,edition_reviews=a.edition_reviews,parser_gold=a.parser_gold,
               temporal_gold=a.temporal_gold,timeout=a.timeout)
        print(json.dumps({k:v for k,v in r.items() if k not in {"qa_commands","rerun_regression"}} |
                         {"regression":r["rerun_regression"]["summary"]},indent=2))
        return 2 if r["failed_qa_commands"] or r["changed_inputs"] or r["review_errors"] or r["rerun_regression"]["summary"]["status"]!="PASS" else 0
    except (OSError,ValueError,TypeError,KeyError) as e:
        print("QA EXECUTION ERROR:",type(e).__name__,file=sys.stderr);return 2
if __name__=="__main__":
    raise SystemExit(main())
