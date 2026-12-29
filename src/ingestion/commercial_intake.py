"""Additive commercial corpus intake, Days 001-008. Local files only.

Run from repository root: python -m src.ingestion.commercial_intake --help
All generated state is isolated in data/processed/commercial/.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parents[2]
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
SCOPES = {"research", "commercial"}
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1,10)), *(f"LPT{i}" for i in range(1,10))}

def safe_id(value: str) -> bool:
    return bool(ID_RE.fullmatch(value)) and value.upper() not in WINDOWS_RESERVED
REQUIRED = {"document_id", "source", "document_type", "file_name"}
POLICY_FIELDS = {"source", "status", "scopes", "allowed_hosts", "evidence", "reviewed_on", "expires_on"}
LEGACY_FIELDS = ["document_id", "source", "document_type", "title", "court", "year",
                 "file_name", "file_path", "file_exists", "file_size", "is_valid_pdf",
                 "page_count", "is_html_saved_as_pdf", "error", "url"]

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def normalized_source(s: str) -> str:
    return s.strip().lower()

def inside(path: Path, parent: Path) -> bool:
    return path.resolve().is_relative_to(parent.resolve())

def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", prefix=".tmp-", dir=path.parent,
                                     encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def atomic_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", prefix=".tmp-", dir=path.parent,
                                     encoding="utf-8", newline="", delete=False) as f:
        tmp = Path(f.name)
        try:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def csv_rows(path: Path, required: set[str]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or not required.issubset(fields):
            raise ValueError(f"Invalid CSV header in {path.name}; required: {sorted(required)}")
        rows = []
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"Malformed CSV row {reader.line_num} in {path.name}")
            rows.append({k: v.strip() for k, v in row.items()})
        return rows

@dataclass(frozen=True)
class Record:
    document_id: str
    source: str
    document_type: str
    title: str
    court: str
    year: str  # Original manifest year, NOT verified judgment date.
    file_name: str
    file_path: str
    url: str
    expected_sha256: str

def parse_manifest(path: Path) -> tuple[list[Record], list[dict]]:
    records: dict[str, Record] = {}
    conflicts: set[str] = set()
    errors: list[dict] = []
    for line, row in enumerate(csv_rows(path, REQUIRED), 2):
        doc_id = row["document_id"]
        name = row["file_name"]
        hash_value = (row.get("sha256") or row.get("sha256_hash") or "").lower()
        year = row.get("year", "")
        reason = ""
        if not safe_id(doc_id):
            reason = "invalid_document_id"
        elif not row["source"]:
            reason = "missing_source"
        elif row["document_type"].lower() != "judgment":
            reason = "not_judgment"
        elif not name or name in {".", ".."} or any(c in name for c in '/\\:*?"<>|') or not name.lower().endswith(".pdf") or name.split(".")[0].upper() in WINDOWS_RESERVED:
            reason = "invalid_pdf_filename"
        elif year and not re.fullmatch(r"\d{4}", year):
            reason = "invalid_metadata_year"
        elif hash_value and not SHA_RE.fullmatch(hash_value):
            reason = "invalid_expected_sha256"
        if reason:
            # A malformed row with an otherwise valid ID must not silently coexist
            # with a valid row under that ID.
            if safe_id(doc_id):
                conflicts.add(doc_id)
            errors.append({"row": line, "document_id": doc_id if safe_id(doc_id) else "", "reason": reason})
            continue
        record = Record(doc_id, normalized_source(row["source"]), "judgment",
                        row.get("title", ""), row.get("court", ""), year, name,
                        row.get("file_path", ""), row.get("url", "") or row.get("source_url", ""),
                        hash_value)
        if doc_id in records and records[doc_id] != record:
            conflicts.add(doc_id)
            errors.append({"row": line, "document_id": doc_id, "reason": "conflicting_document_id"})
        else:
            records[doc_id] = record
    aliases: dict[str, list[str]] = {}
    for key in records:
        aliases.setdefault(key.casefold(), []).append(key)
    for values in aliases.values():
        if len(values) > 1:
            conflicts.update(values)
            errors.extend({"row": "", "document_id": key, "reason": "case_insensitive_document_id_collision"} for key in values)
    return [records[k] for k in sorted(records) if k not in conflicts], errors

def load_policy(path: Path) -> dict[str, dict]:
    policies = {}
    for row in csv_rows(path, POLICY_FIELDS):
        key = normalized_source(row["source"])
        if not key or key in policies:
            raise ValueError("Empty or duplicate policy source")
        if row["status"] not in {"PENDING", "APPROVED", "DENIED"}:
            raise ValueError(f"Unknown policy status for {key}")
        scopes = {x.strip() for x in row["scopes"].split(";") if x.strip()}
        if not scopes <= SCOPES:
            raise ValueError(f"Invalid policy scopes for {key}")
        for field in ("reviewed_on", "expires_on"):
            if row[field]:
                date.fromisoformat(row[field])
        policies[key] = row
    return policies

def policy_decision(record: Record, policies: dict[str, dict], scope: str,
                    today: date | None = None) -> str | None:
    if scope not in SCOPES:
        raise ValueError("Invalid scope")
    today = today or datetime.now(timezone.utc).date()
    row = policies.get(record.source)
    if not row or row["status"] != "APPROVED":
        return "source_not_approved"
    scopes = {s.strip() for s in row["scopes"].split(";")}
    if scope not in scopes:
        return "scope_not_approved"
    if not row["evidence"] or not row["reviewed_on"]:
        return "approval_evidence_missing"
    if date.fromisoformat(row["reviewed_on"]) > today:
        return "approval_review_date_future"
    if row["expires_on"] and date.fromisoformat(row["expires_on"]) < today:
        return "approval_expired"
    hosts = {h.strip().lower() for h in row["allowed_hosts"].split(";") if h.strip()}
    if record.url:
        try:
            url = urlsplit(record.url)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                return "invalid_source_url"
            if not hosts or url.hostname.lower() not in hosts:
                return "source_host_not_approved"
        except ValueError:
            return "invalid_source_url"
    elif hosts:
        return "missing_source_url"
    return None

def resolve_local_pdf(record: Record, root: Path) -> Path:
    raw = root / "data" / "raw"
    sample = raw / "sample_cases"
    value = record.file_path
    candidate = None
    if value:
        # Existing manifests use absolute Windows paths. If they are from another
        # machine, only a matching basename may be relocated into sample_cases.
        wp = PureWindowsPath(value)
        p = Path(value)
        foreign_windows = bool(wp.drive) and not p.is_absolute()
        if not foreign_windows:
            if p.is_absolute() and p.name != record.file_name:
                raise ValueError("file_name_path_mismatch")
            candidate = p if p.is_absolute() else root / p
            if not inside(candidate, raw):
                if p.is_absolute() and p.name == record.file_name:
                    candidate = None  # old absolute path: relocate, never read outside raw
                else:
                    raise ValueError("path_outside_raw")
            elif candidate.name != record.file_name:
                raise ValueError("file_name_path_mismatch")
            elif not candidate.is_file():
                candidate = None
        elif wp.name != record.file_name:
            raise ValueError("file_name_path_mismatch")
    candidate = candidate or sample / record.file_name
    if not inside(candidate, raw):
        raise ValueError("path_outside_raw")
    if not candidate.is_file():
        raise FileNotFoundError("local_pdf_missing")
    return candidate.resolve()

@dataclass(frozen=True)
class Asset:
    sha256: str
    size: int
    pages: int
    path: Path

def archive_pdf(path: Path, store: Path, expected: str, max_bytes: int,
                max_pages: int) -> Asset:
    """Copy approved local bytes to a temp file; validate then publish by hash."""
    import fitz
    store.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=".incoming-", suffix=".pdf", dir=store)
    tmp = Path(filename)
    h = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as dst, path.open("rb") as src:
            if not src.read(5) == b"%PDF-":
                raise ValueError("invalid_pdf_signature")
            src.seek(0)
            for block in iter(lambda: src.read(1024 * 1024), b""):
                size += len(block)
                if size > max_bytes:
                    raise ValueError("pdf_size_limit")
                h.update(block)
                dst.write(block)
            dst.flush()
            os.fsync(dst.fileno())
        sha = h.hexdigest()
        if expected and sha != expected:
            raise ValueError("expected_hash_mismatch")
        try:
            with fitz.open(tmp) as doc:
                if not doc.is_pdf or doc.needs_pass or doc.is_repaired:
                    raise ValueError("pdf_encrypted_repaired_or_invalid")
                pages = doc.page_count
                if pages < 1 or pages > max_pages:
                    raise ValueError("pdf_page_limit")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("pdf_parse_failure") from exc
        final = store / sha[:2] / (sha + ".pdf")
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            if sha_file(final) != sha:
                raise ValueError("archive_integrity_failure")
        else:
            os.replace(tmp, final)
        return Asset(sha, size, pages, final.resolve())
    finally:
        tmp.unlink(missing_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, scope TEXT NOT NULL,
  created_at TEXT NOT NULL, max_bytes INTEGER NOT NULL, max_pages INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs(
  run_id TEXT NOT NULL REFERENCES runs(run_id), document_id TEXT NOT NULL,
  payload TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  sha256 TEXT, size INTEGER, pages INTEGER, asset_path TEXT,
  attempts INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
  PRIMARY KEY(run_id,document_id)
);
CREATE TABLE IF NOT EXISTS versions(
  document_id TEXT NOT NULL, sha256 TEXT NOT NULL, source TEXT NOT NULL,
  status TEXT NOT NULL, duplicate_of TEXT, first_seen TEXT NOT NULL,
  PRIMARY KEY(document_id,sha256)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_current ON versions(document_id) WHERE status='CURRENT';
CREATE UNIQUE INDEX IF NOT EXISTS one_current_casefold ON versions(document_id COLLATE NOCASE) WHERE status='CURRENT';
CREATE UNIQUE INDEX IF NOT EXISTS one_current_hash ON versions(sha256) WHERE status='CURRENT';
"""
def connect(state: Path) -> sqlite3.Connection:
    state.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(state / "intake.sqlite3", timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn

def init_run(conn: sqlite3.Connection, records: list[Record], fingerprint: str, scope: str,
             resume: str | None, max_bytes: int, max_pages: int) -> str:
    rid = resume or uuid.uuid4().hex
    if not ID_RE.fullmatch(rid):
        raise ValueError("invalid_run_id")
    with conn:
        if resume:
            row = conn.execute("SELECT * FROM runs WHERE run_id=?", (rid,)).fetchone()
            if row is None or (row["fingerprint"], row["scope"], row["max_bytes"], row["max_pages"]) != (fingerprint, scope, max_bytes, max_pages):
                raise ValueError("resume_requires_same_manifest_policy_and_limits")
        else:
            conn.execute("INSERT INTO runs VALUES(?,?,?,?,?,?)",
                         (rid, fingerprint, scope, now(), max_bytes, max_pages))
            conn.executemany("INSERT INTO jobs(run_id,document_id,payload,status,updated_at) VALUES(?,?,?,'PENDING',?)",
                             [(rid, rec.document_id, json.dumps(asdict(rec), sort_keys=True), now()) for rec in records])
    return rid

def classify_version(conn: sqlite3.Connection, rec: Record, asset: Asset) -> tuple[str, str]:
    current = conn.execute("SELECT * FROM versions WHERE document_id=? COLLATE NOCASE AND status='CURRENT'", (rec.document_id,)).fetchone()
    if current and current["document_id"] != rec.document_id:
        return "REVIEW", "case_insensitive_document_id_collision"
    if current and current["source"] != rec.source:
        return "REVIEW", "document_id_source_conflict"
    if current and current["sha256"] == asset.sha256:
        return "UNCHANGED", ""
    duplicate = conn.execute("SELECT document_id FROM versions WHERE sha256=? AND status='CURRENT'", (asset.sha256,)).fetchone()
    if current:
        status, result, reason = "REVISION_CANDIDATE", "REVIEW", "changed_bytes_requires_review"
    elif duplicate:
        status, result, reason = "DUPLICATE_CANDIDATE", "REVIEW", "identical_bytes_other_document"
    else:
        status, result, reason = "CURRENT", "READY", ""
    conn.execute("INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?,?)",
                 (rec.document_id, asset.sha256, rec.source, status,
                  duplicate["document_id"] if duplicate else None, now()))
    # Prior unresolved version could be under another source or candidate state.
    row = conn.execute("SELECT status,source FROM versions WHERE document_id=? AND sha256=?",
                       (rec.document_id, asset.sha256)).fetchone()
    if row["status"] != status or row["source"] != rec.source:
        return "REVIEW", "existing_version_conflict"
    return result, reason

def handle_job(conn: sqlite3.Connection, rid: str, doc_id: str, root: Path,
               state: Path, policies: dict, scope: str, max_bytes: int,
               max_pages: int) -> None:
    # Serialize per-job transactions; a crash rolls back the job update. An
    # already archived orphan is safe to reuse on retry. One writer at a time.
    conn.execute("BEGIN IMMEDIATE")
    try:
        job = conn.execute("SELECT * FROM jobs WHERE run_id=? AND document_id=?", (rid, doc_id)).fetchone()
        if job["status"] not in {"PENDING", "FAILED"}:
            conn.commit()
            return
        rec = Record(**json.loads(job["payload"]))
        asset = None
        reason = policy_decision(rec, policies, scope)
        if reason:
            status = "BLOCKED"
        else:
            try:
                path = resolve_local_pdf(rec, root)
                asset = archive_pdf(path, state / "objects", rec.expected_sha256, max_bytes, max_pages)
            except FileNotFoundError:
                status, reason = "FAILED", "local_pdf_missing"
            except ValueError as exc:
                status, reason = "FAILED", str(exc)
            except OSError:
                status, reason = "FAILED", "local_io_error"
            else:
                status, reason = classify_version(conn, rec, asset)
        conn.execute("""UPDATE jobs SET status=?,reason=?,sha256=?,size=?,pages=?,asset_path=?,
                        attempts=attempts+1,updated_at=? WHERE run_id=? AND document_id=?""",
                     (status, reason or "", asset.sha256 if asset else None, asset.size if asset else None,
                      asset.pages if asset else None, str(asset.path) if asset else None, now(), rid, doc_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

def run_rows(conn: sqlite3.Connection, rid: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM jobs WHERE run_id=? ORDER BY document_id", (rid,)).fetchall()

def report_run(conn: sqlite3.Connection, rid: str, state: Path, rejected: list[dict],
               scope: str, fingerprint: str, policies: dict) -> dict:
    rows = run_rows(conn, rid)
    run_dir = state / "runs" / rid
    legacy = []
    results = []
    coverage = Counter()
    for job in rows:
        rec = Record(**json.loads(job["payload"]))
        status, reason = job["status"], job["reason"]
        if status in {"READY", "UNCHANGED"}:
            # Recheck review expiration and asset integrity before materializing export.
            issue = policy_decision(rec, policies, scope)
            asset = Path(job["asset_path"])
            if issue:
                status, reason = "BLOCKED", issue
            elif not inside(asset, state / "objects") or not asset.is_file() or sha_file(asset) != job["sha256"]:
                status, reason = "FAILED", "archive_integrity_failure"
            else:
                legacy.append({**asdict(rec), "file_path": str(asset), "file_exists": True,
                               "file_size": job["size"], "is_valid_pdf": True, "page_count": job["pages"],
                               "is_html_saved_as_pdf": False, "error": "", "sha256": job["sha256"]})
                coverage[(rec.source, rec.court or "UNKNOWN", rec.year or "UNKNOWN")] += 1
        results.append({"document_id": rec.document_id, "source": rec.source, "status": status,
                        "reason": reason, "sha256": job["sha256"] or "", "attempts": job["attempts"]})
    counts = Counter(row["status"] for row in results)
    summary = {"version": VERSION, "run_id": rid, "scope": scope, "input_fingerprint": fingerprint,
               "manifest_records": len(rows), "rejected_manifest_rows": len(rejected),
               "exported_documents": len(legacy), "statuses": dict(counts),
               "verified_local_bytes_only": True, "legal_validity_verified": False,
               "created_at": now()}
    atomic_csv(run_dir / "manifest_ready.csv", LEGACY_FIELDS + ["sha256"], legacy)
    atomic_csv(run_dir / "intake_results.csv", ["document_id","source","status","reason","sha256","attempts"], results)
    atomic_csv(run_dir / "manifest_rejections.csv", ["row","document_id","reason"], rejected)
    atomic_csv(run_dir / "coverage.csv", ["source","court","metadata_year","documents"],
               [{"source": a, "court": b, "metadata_year": c, "documents": n}
                for (a,b,c), n in sorted(coverage.items())])
    versions = [dict(r) for r in conn.execute("SELECT * FROM versions ORDER BY document_id,sha256")]
    atomic_csv(run_dir / "version_registry.csv", ["document_id","sha256","source","status","duplicate_of","first_seen"], versions)
    summary["export_manifest_sha256"] = sha_file(run_dir / "manifest_ready.csv")
    atomic_json(run_dir / "summary.json", summary)
    return summary

BASELINE_FILES = ["data/raw/manifest_deduped.csv","data/raw/corpus_registry.csv",
                  "data/processed/legal_chunks.jsonl","data/processed/citation_treatments_resolved.jsonl",
                  "data/processed/statute_provisions.jsonl","data/processed/judgment_dates.jsonl",
                  "data/processed/authority_temporal_status.jsonl",
                  "src/processing/process_corpus.py","src/ingestion/crawlers/download_manager.py"]
def baseline(root: Path, state: Path) -> dict:
    artifacts = []
    for rel in BASELINE_FILES:
        path = root / rel
        row = {"path": rel, "exists": path.is_file()}
        if row["exists"]:
            row.update({"bytes": path.stat().st_size, "sha256": sha_file(path)})
            if path.suffix == ".jsonl":
                total = invalid = 0
                with path.open(encoding="utf-8-sig") as f:
                    for line in f:
                        if line.strip():
                            total += 1
                            try:
                                if not isinstance(json.loads(line), dict):
                                    invalid += 1
                            except json.JSONDecodeError:
                                invalid += 1
                row.update({"rows": total, "invalid_jsonl_rows": invalid})
            elif path.suffix == ".csv":
                with path.open(encoding="utf-8-sig", newline="") as f:
                    reader = csv.reader(f)
                    next(reader, None)
                    row["rows"] = sum(1 for r in reader if r)
        artifacts.append(row)
    result = {"created_at": now(), "version": VERSION, "artifacts": artifacts,
              "note": "Presence/byte fingerprint only; not a correctness or rights certification."}
    atomic_json(state / "baseline.json", result)
    return result

def intake(root: Path, manifest: Path, policy: Path, scope: str, resume: str | None = None,
           max_bytes: int = 100 * 1024 * 1024, max_pages: int = 3000) -> dict:
    if max_bytes < 1 or max_pages < 1:
        raise ValueError("Limits must be positive")
    state = root / "data" / "processed" / "commercial"
    # The fingerprint includes raw CSV bytes. No existing input is rewritten.
    before = (sha_file(manifest), sha_file(policy))
    records, rejected = parse_manifest(manifest)
    policies = load_policy(policy)
    if before != (sha_file(manifest), sha_file(policy)):
        raise ValueError("input_changed_during_read")
    fingerprint = hashlib.sha256((":".join(before)).encode()).hexdigest()
    with closing(connect(state)) as conn:
        rid = init_run(conn, records, fingerprint, scope, resume, max_bytes, max_pages)
        print(f"Run ID: {rid}", flush=True)
        for job in run_rows(conn, rid):
            handle_job(conn, rid, job["document_id"], root, state, policies, scope, max_bytes, max_pages)
        return report_run(conn, rid, state, rejected, scope, fingerprint, policies)

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root; defaults to this project.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("baseline")
    check = commands.add_parser("validate")
    run = commands.add_parser("run")
    for cmd in (check, run):
        cmd.add_argument("--manifest", type=Path)
        cmd.add_argument("--policy", type=Path)
        cmd.add_argument("--scope", choices=sorted(SCOPES), default="research")
    run.add_argument("--resume")
    run.add_argument("--max-mib", type=int, default=100)
    run.add_argument("--max-pages", type=int, default=3000)
    args = parser.parse_args()
    root = args.root.resolve()
    state = root / "data" / "processed" / "commercial"
    try:
        if args.command == "baseline":
            result = baseline(root, state)
        else:
            manifest = args.manifest or root / "data" / "raw" / "manifest_deduped.csv"
            policy = args.policy or root / "data" / "raw" / "commercial_source_policy.csv"
            if args.command == "validate":
                rows, rejected = parse_manifest(manifest)
                policies = load_policy(policy)
                decisions = Counter(policy_decision(r, policies, args.scope) or "approved" for r in rows)
                result = {"valid_records": len(rows), "rejected_rows": len(rejected),
                          "policy_decisions": dict(decisions), "rejections": rejected,
                          "note": "Manifest shape and local policy only; PDF bytes not inspected."}
                atomic_json(state / "validation.json", result)
            else:
                result = intake(root, manifest, policy, args.scope, args.resume,
                                args.max_mib * 1024 * 1024, args.max_pages)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if args.command == "validate" and (result["rejected_rows"] or result["policy_decisions"].get("approved",0) != result["valid_records"] or not result["valid_records"]):
            return 2
        if args.command == "run" and (not result["exported_documents"] or result["rejected_manifest_rows"] or result["exported_documents"] != result["manifest_records"]):
            return 2
        return 0
    except (OSError, ValueError, sqlite3.Error, csv.Error, ImportError) as exc:
        print(f"Intake failed: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
