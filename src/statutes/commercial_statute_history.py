"""Days 053–055: append-only, evidence-attested history; never automatic legal effect.

A file hash proves local byte identity, not authenticity, rights, completeness,
or operative law. Each evidence source and temporal assertion requires review.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
import json
import os
import re
import sqlite3
import uuid

import fitz

from src.ingestion.commercial_intake import sha_file
from src.ingestion.commercial_release import canonical, hash_value, state_dir
from src.processing.commercial_evidence import digest
from src.citations.commercial_temporal_evidence import iso_day, date_range, DATE_RX, parse_day
from src.statutes.commercial_statute_audit import pdf_path, sid, STATUTES, TOP
from src.statutes.commercial_provision_resolution import ALLOWED, norm_number

ACTIONS = {"INSERTION", "SUBSTITUTION", "OMISSION", "COMMENCEMENT", "REPEAL"}
EDITION_KINDS = {"ENACTED_EDITION", "CONSOLIDATED_EDITION", "HISTORICAL_EDITION"}
SOURCE_KINDS = EDITION_KINDS | {"AMENDMENT_INSTRUMENT", "COMMENCEMENT_NOTIFICATION", "REPEAL_INSTRUMENT"}
ID_RX = re.compile(r"[0-9a-f]{64}")
RECORD_TYPES = {"SOURCE", "EVENT", "VERSION", "TRANSITION", "CROSSWALK", "INTERPRETATION", "GOLD"}
DDL = """
CREATE TABLE IF NOT EXISTS records(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_kind ON records(kind);
CREATE TRIGGER IF NOT EXISTS records_no_update BEFORE UPDATE ON records
BEGIN SELECT RAISE(ABORT,'immutable statute record'); END;
CREATE TRIGGER IF NOT EXISTS records_no_delete BEFORE DELETE ON records
BEGIN SELECT RAISE(ABORT,'immutable statute record'); END;
"""

def text_field(obj, key):
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError("required_" + key)
    return val.strip()

def day(value):
    return iso_day(value).isoformat()

def review(obj):
    return {"reviewer": text_field(obj, "reviewer"), "review_ref": text_field(obj, "review_ref"),
            "reviewed_on": day(obj["reviewed_on"])}

def statute(value):
    s = sid(value)
    if s not in STATUTES:
        raise ValueError("unknown_statute_id")
    return s

def key(value):
    """Stable canonical identity, not an edition or a legal-entitlement claim."""
    if not isinstance(value, str):
        raise ValueError("provision_key_required")
    segments = value.split("/")
    parts = segments[0].split(":")
    if len(parts) != 3 or not 1 <= len(segments) <= 12:
        raise ValueError("invalid_provision_key")
    s, typ, num = statute(parts[0]), parts[1].upper(), parts[2]
    if typ not in TOP or (s == "CONST_INDIA_1950") != (typ == "ARTICLE"):
        raise ValueError("invalid_provision_key_type")
    if not re.fullmatch(r"[1-9][0-9]{0,3}[A-Za-z]{0,3}", num):
        raise ValueError("invalid_top_number")
    out = [s + ":" + typ + ":" + num.upper()]
    for seg in segments[1:]:
        p = seg.split(":")
        if len(p) != 2:
            raise ValueError("invalid_child_key")
        child, number = p[0].upper(), norm_number(p[1], p[0].upper())
        if child not in ALLOWED.get(typ, set()) or not re.fullmatch(r"[A-Z0-9]{1,12}", number):
            raise ValueError("invalid_child_hierarchy")
        out.append(child + ":" + number)
        typ = child
    return "/".join(out)

def statute_of(k):
    return key(k).split(":", 1)[0]

def covers_target(event, provision_key):
    return event["statute_id"] == statute_of(provision_key) and (
        event["target_key"] == provision_key or
        (event["target_key"] is None and event["action"] in {"COMMENCEMENT", "REPEAL"}))

def affects_target(event, provision_key):
    return covers_target(event,provision_key) or (
        event["statute_id"]==statute_of(provision_key) and
        event["target_key"] is not None and provision_key.startswith(event["target_key"]+"/"))

def normalized(s):
    return " ".join(s.split())

class Store:
    def __init__(self, root, *, synthetic=False):
        self.root = Path(root)
        self.synthetic = synthetic
        self.directory = state_dir(self.root) / ("statute_history_demo" if synthetic else "statute_history")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.db = self.directory / "history.sqlite3"
        with closing(self.connect()) as c:
            c.executescript(DDL)

    def connect(self):
        c = sqlite3.connect(self.db, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def _decode(self, row):
        payload = json.loads(row["payload"])
        if hash_value(payload) != row["id"] or payload["record_type"] != row["kind"] or payload["synthetic"] is not self.synthetic:
            raise ValueError("history_record_integrity_failure")
        return {**payload, "record_id": row["id"]}

    def get(self, record_id, kind=None, *, conn=None):
        if not isinstance(record_id, str) or not ID_RX.fullmatch(record_id):
            raise ValueError("invalid_record_id")
        if conn is None:
            with closing(self.connect()) as c:
                return self.get(record_id, kind, conn=c)
        row = conn.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None or (kind and row["kind"] != kind):
            raise ValueError("missing_" + (kind or "record").lower())
        return self._decode(row)

    def list(self, kind, *, conn=None):
        if kind not in RECORD_TYPES:
            raise ValueError("invalid_record_type")
        if conn is None:
            with closing(self.connect()) as c:
                return self.list(kind, conn=c)
        return [self._decode(r) for r in conn.execute("SELECT * FROM records WHERE kind=? ORDER BY id", (kind,))]

    def _put(self, kind, payload, conn):
        if kind not in RECORD_TYPES or "record_id" in payload:
            raise ValueError("invalid_record_payload")
        obj = {**payload, "record_type": kind, "schema_version": 1, "synthetic": self.synthetic,
               "publication_allowed": False, "legal_applicability": "NOT_DETERMINED"}
        rid = hash_value(obj)
        existing = conn.execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
        if existing:
            self._decode(existing)
        else:
            conn.execute("INSERT INTO records(id,kind,payload) VALUES(?,?,?)", (rid, kind, canonical(obj)))
        return {**obj, "record_id": rid}

    def _asset(self, h):
        if not isinstance(h, str) or not ID_RX.fullmatch(h):
            raise ValueError("invalid_pdf_hash")
        path = self.directory / "objects" / (h + ".pdf")
        if path.resolve().parent != (self.directory / "objects").resolve():
            raise ValueError("unsafe_object_path")
        return path

    def _archive(self, path, h):
        dest = self._asset(h)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            temp = dest.parent / (uuid.uuid4().hex + ".tmp")
            try:
                with path.open("rb") as src, temp.open("xb") as dst:
                    while block := src.read(1024*1024):
                        dst.write(block)
                    dst.flush()
                    os.fsync(dst.fileno())
                if sha_file(temp) != h:
                    raise ValueError("source_changed_during_archive")
                # The bytes are content-addressed. Races publish identical bytes only.
                os.replace(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
        if sha_file(dest) != h or sha_file(path) != h:
            raise ValueError("source_archive_integrity_failure")

    def _span(self, path, h, ev):
        if ev.get("pdf_sha256") != h or sha_file(path) != h:
            raise ValueError("source_pdf_hash_mismatch")
        i, a, b = ev["page_index"], ev["start_char"], ev["end_char"]
        if any(type(x) is not int for x in (i,a,b)) or i < 0:
            raise ValueError("invalid_page_span")
        with fitz.open(path) as pdf:
            if pdf.is_encrypted or i >= pdf.page_count:
                raise ValueError("invalid_page_or_pdf")
            native = pdf[i].get_text("text")
        if sha_file(path) != h or not 0 <= a < b <= len(native) or ev.get("page_text_sha256") != digest(native) or ev.get("text") != native[a:b] or not native[a:b].strip():
            raise ValueError("source_span_mismatch")
        return {"pdf_sha256": h, "page_index": i, "page_text_sha256": digest(native),
                "start_char": a, "end_char": b, "text": native[a:b]}

    def source(self, req, conn):
        if req.get("synthetic") is not self.synthetic:
            raise ValueError("explicit_dataset_flag_required")
        if req.get("source_kind") not in SOURCE_KINDS:
            raise ValueError("invalid_source_kind")
        r = review(req)
        for f in ("edition_label", "official_source_ref", "rights_evidence_ref", "edition_review_ref"):
            r[f] = text_field(req, f)
        if req.get("edition_confirmed") is not True:
            raise ValueError("edition_review_required")
        if req["source_kind"] in EDITION_KINDS and req.get("complete_edition") is not True:
            raise ValueError("complete_edition_attestation_required")
        url = text_field(req, "source_url")
        u = urlsplit(url)
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError("invalid_source_url")
        if not isinstance(req.get("statute_ids"), list) or not req["statute_ids"]:
            raise ValueError("source_statutes_required")
        statutes = sorted({statute(s) for s in req["statute_ids"]})
        observed = day(req["observed_on"])
        if observed > r["reviewed_on"]:
            raise ValueError("review_before_source_observation")
        p = pdf_path(self.root, req["file_name"])
        h = req["pdf_sha256"]
        if not isinstance(h, str) or not ID_RX.fullmatch(h) or sha_file(p) != h:
            raise ValueError("source_pdf_hash_mismatch")
        ev = self._span(p, h, req["edition_span"])
        with fitz.open(p) as pdf:
            if pdf.is_encrypted or pdf.page_count < 1:
                raise ValueError("invalid_pdf")
            page_count = pdf.page_count
        self._archive(p,h)
        return self._put("SOURCE", {**r, "statute_ids": statutes, "source_kind": req["source_kind"],
            "source_url": url, "pdf_sha256": h, "page_count": page_count, "observed_on": observed,
            "edition_span": ev, "complete_edition": req.get("complete_edition") is True,
            "edition_state": "REVIEWER_ATTESTED_LOCAL_EDITION", "independently_verified": False}, conn)

    def verify_span(self, ev, conn, *, required_statute=None, edition_only=False):
        source = self.get(ev["source_id"], "SOURCE", conn=conn)
        if required_statute and required_statute not in source["statute_ids"]:
            raise ValueError("evidence_wrong_statute")
        if edition_only and source["source_kind"] not in EDITION_KINDS:
            raise ValueError("enacted_edition_evidence_required")
        self._span(self._asset(source["pdf_sha256"]), source["pdf_sha256"], source["edition_span"])
        span = self._span(self._asset(source["pdf_sha256"]), source["pdf_sha256"], ev)
        return {**span, "source_id": source["record_id"]}

    def spans(self, seq, conn, **kwargs):
        if not isinstance(seq, list) or not seq:
            raise ValueError("source_spans_required")
        rows = [self.verify_span(ev, conn, **kwargs) for ev in seq]
        if len({(s["source_id"],s["page_index"],s["start_char"],s["end_char"]) for s in rows}) != len(rows):
            raise ValueError("duplicate_evidence_span")
        return rows

    def available(self, r, spans, conn):
        days = [r["reviewed_on"]]
        for ev in spans:
            src = self.get(ev["source_id"], "SOURCE", conn=conn)
            days += [src["observed_on"], src["reviewed_on"]]
        if max(days) > r["reviewed_on"]:
            raise ValueError("review_predates_source_review")
        return max(days)

    def event(self, req, conn):
        r = review(req)
        s = statute(req["statute_id"])
        act = req["action"]
        if act not in ACTIONS:
            raise ValueError("invalid_amendment_action")
        target = key(req["target_key"]) if req.get("target_key") is not None else None
        if target and statute_of(target) != s:
            raise ValueError("amendment_target_statute_mismatch")
        if target is None and act not in {"COMMENCEMENT", "REPEAL"}:
            raise ValueError("provision_target_required")
        evidence = self.verify_span(req["action_evidence"], conn, required_statute=s)
        precision = req["date_precision"]
        lo, hi = date_range(precision, req.get("date_value"))
        date_evidence = None
        if precision == "UNKNOWN":
            text_field(req, "unknown_date_reason")
            if req.get("date_evidence") is not None:
                raise ValueError("unknown_date_cannot_claim_exact_evidence")
        else:
            date_evidence = self.verify_span(req["date_evidence"], conn, required_statute=s)
            dates = set()
            for m in DATE_RX.finditer(date_evidence["text"]):
                try:
                    dates.add(parse_day(m.group()))
                except ValueError:
                    pass
            if precision == "EXACT" and req["date_value"] not in dates:
                raise ValueError("date_value_not_in_evidence")
            if precision == "YEAR" and not re.search(r"(?<!\d)" + req["date_value"] + r"(?!\d)", date_evidence["text"]):
                raise ValueError("year_not_in_evidence")
        before = self.spans(req["before_spans"], conn, required_statute=s, edition_only=True) if req.get("before_spans") else []
        after = self.spans(req["after_spans"], conn, required_statute=s, edition_only=True) if req.get("after_spans") else []
        if act == "SUBSTITUTION" and (not before or not after):
            raise ValueError("substitution_requires_old_and_new_text")
        if act == "INSERTION" and (before or not after):
            raise ValueError("insertion_requires_new_text_only")
        if act == "OMISSION" and (not before or after):
            raise ValueError("omission_requires_old_text_only")
        if act == "REPEAL" and target and not before:
            raise ValueError("provision_repeal_requires_old_text")
        if act in {"OMISSION", "REPEAL"} and after:
            raise ValueError("removal_cannot_claim_new_body")
        availability = self.available(r, [evidence] + ([date_evidence] if date_evidence else []) + before + after, conn)
        return self._put("EVENT", {**r, "statute_id": s, "target_key": target, "action": act,
            "observed_change": text_field(req, "observed_change"),
            "action_evidence": evidence, "date_precision": precision, "date_value": req.get("date_value"),
            "date_min": lo, "date_max": hi, "date_evidence": date_evidence,
            "unknown_date_reason": req.get("unknown_date_reason") if precision == "UNKNOWN" else None,
            "before_spans": before, "after_spans": after, "available_on": availability,
            "legal_effect": "REVIEWER_ATTESTED_OBSERVATION_ONLY"}, conn)

    def event_checked(self, rid, conn):
        e = self.get(rid,"EVENT",conn=conn)
        for span in [e["action_evidence"]] + ([e["date_evidence"]] if e["date_evidence"] else []) + e["before_spans"] + e["after_spans"]:
            self.verify_span(span,conn,required_statute=e["statute_id"])
        return e

    @staticmethod
    def body(spans):
        return "\n".join(x["text"] for x in spans)

    def version(self, req, conn):
        r = review(req)
        k = key(req["provision_key"])
        s = statute_of(k)
        spans = self.spans(req["body_spans"],conn,required_statute=s,edition_only=True)
        source_ids = {x["source_id"] for x in spans}
        if len(source_ids) != 1:
            raise ValueError("version_body_requires_single_edition")
        ordered = sorted(spans,key=lambda x:(x["page_index"], x["start_char"]))
        if ordered != spans or any(a["page_index"] == b["page_index"] and a["end_char"] > b["start_char"] for a,b in zip(spans,spans[1:])):
            raise ValueError("version_body_span_order_or_overlap")
        body = self.body(spans)
        start = self.event_checked(req["start_event_id"],conn)
        if not covers_target(start,k) or start["action"] not in {"COMMENCEMENT","INSERTION","SUBSTITUTION"}:
            raise ValueError("invalid_version_start_event")
        if start["after_spans"] and normalized(self.body(start["after_spans"])) != normalized(body):
            raise ValueError("start_event_new_text_mismatch")
        end_kind = req["end_kind"]
        end = None
        if end_kind == "EVENT":
            end = self.event_checked(req["end_event_id"],conn)
            if not covers_target(end,k) or end["action"] not in {"SUBSTITUTION","OMISSION","REPEAL"}:
                raise ValueError("invalid_version_end_event")
            if end["before_spans"] and normalized(self.body(end["before_spans"])) != normalized(body):
                raise ValueError("end_event_old_text_mismatch")
            if start["date_min"] and end["date_max"] and start["date_min"] >= end["date_max"]:
                raise ValueError("invalid_effective_interval")
        elif end_kind in {"OPEN_REVIEWED","UNKNOWN"}:
            if req.get("end_event_id") is not None:
                raise ValueError("unexpected_end_event")
            text_field(req,"end_reason")
        else:
            raise ValueError("invalid_end_kind")
        through = day(req["coverage_through"])
        coverage = self.verify_span(req["coverage_evidence"],conn,required_statute=s)
        available = self.available(r,spans+[coverage],conn)
        if through > r["reviewed_on"] or any(e["available_on"] > r["reviewed_on"] for e in [start]+([end] if end else [])):
            raise ValueError("version_review_predates_evidence")
        # A reviewed horizon is mandatory; no open-ended assumption of current law.
        if start["date_min"] and through < start["date_min"]:
            raise ValueError("coverage_before_version_start")
        interval = {"start_event_id":start["record_id"],"start_precision":start["date_precision"],
            "start_min":start["date_min"],"start_max":start["date_max"],"end_kind":end_kind,
            "end_event_id":end["record_id"] if end else None,
            "end_precision":end["date_precision"] if end else "UNKNOWN",
            "end_min":end["date_min"] if end else None,"end_max":end["date_max"] if end else None}
        return self._put("VERSION",{**r,"statute_id":s,"provision_key":k,
            "stable_provision_id":hash_value({"provision_key":k}), "edition_source_id":next(iter(source_ids)),
            "body":body,"body_sha256":digest(body),"body_spans":spans,
            "interval":interval,"coverage_through":through,"coverage_evidence":coverage,
            "coverage_review_ref":text_field(req,"coverage_review_ref"),"end_reason":req.get("end_reason"),
            "available_on":available,"effective_interval_state":"REVIEWER_ATTESTED_ONLY"},conn)

    def version_checked(self,rid,conn):
        v=self.get(rid,"VERSION",conn=conn)
        spans=[self.verify_span(ev,conn,required_statute=v["statute_id"],edition_only=True) for ev in v["body_spans"]]
        if self.body(spans)!=v["body"] or digest(v["body"])!=v["body_sha256"]:
            raise ValueError("version_body_integrity_failure")
        self.verify_span(v["coverage_evidence"],conn,required_statute=v["statute_id"])
        self.event_checked(v["interval"]["start_event_id"],conn)
        if v["interval"]["end_event_id"]:
            self.event_checked(v["interval"]["end_event_id"],conn)
        return v

    def transition(self, req, conn):
        r=review(req)
        old,new=statute(req["old_statute_id"]),statute(req["new_statute_id"])
        if old==new:
            raise ValueError("transition_requires_distinct_statutes")
        repeal=self.event_checked(req["repeal_event_id"],conn)
        if repeal["statute_id"]!=old or repeal["action"]!="REPEAL" or repeal["target_key"] is not None:
            raise ValueError("act_repeal_event_required")
        commencement=self.event_checked(req["commencement_event_id"],conn)
        if commencement["statute_id"]!=new or commencement["action"]!="COMMENCEMENT" or commencement["target_key"] is not None:
            raise ValueError("act_commencement_event_required")
        savings=self.spans(req["savings_spans"],conn,required_statute=new)
        if max(repeal["available_on"],commencement["available_on"])>r["reviewed_on"]:
            raise ValueError("transition_review_predates_event")
        factors=req["required_fact_dates"]
        if not isinstance(factors,list) or not factors or len(factors)!=len(set(factors)) or any(not isinstance(x,str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}",x) for x in factors):
            raise ValueError("invalid_transition_factors")
        return self._put("TRANSITION",{**r,"old_statute_id":old,"new_statute_id":new,
            "repeal_event_id":repeal["record_id"],"commencement_event_id":commencement["record_id"],
            "savings_spans":savings,"required_fact_dates":sorted(factors),"reviewed_scope":text_field(req,"reviewed_scope"),
            "observed_savings":text_field(req,"observed_savings"),
            "available_on":self.available(r,savings,conn),"automatic_substitution":False},conn)

    def add(self, kind, requests):
        """One transaction per batch. Existing matching content is idempotent."""
        if not isinstance(requests,list) or not requests:
            raise ValueError("nonempty_request_batch_required")
        if kind in {"CROSSWALK","INTERPRETATION","GOLD"}:
            from src.statutes.commercial_statute_comparison import import_record
            fn=lambda req,c:import_record(self,kind,req,c)
        elif kind in {"SOURCE","EVENT","VERSION","TRANSITION"}:
            fn=getattr(self,kind.lower())
        else:
            raise ValueError("invalid_record_type")
        with closing(self.connect()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                result=[fn(req,c) for req in requests]
                c.commit()
                return result
            except BaseException:
                c.rollback()
                raise

    def as_of(self, provision_key, as_of, knowledge_as_of):
        k=key(provision_key)
        cutoff, knowledge=day(as_of),day(knowledge_as_of)
        if cutoff>knowledge:
            return self._unknown(k,cutoff,knowledge,"AS_OF_AFTER_KNOWLEDGE")
        with closing(self.connect()) as c:
            rows=[v for v in self.list("VERSION",conn=c) if v["provision_key"]==k and v["available_on"]<=knowledge]
            # Any known event with uncertain or later effect may invalidate a reviewed
            # interval if it was not explicitly captured by that version.
            events=[e for e in self.list("EVENT",conn=c) if e["available_on"]<=knowledge and affects_target(e,k)]
            definite=[];possible=[]
            for r in rows:
                v=self.version_checked(r["record_id"],c)
                iv=v["interval"]
                if iv["start_min"] and iv["start_min"]>cutoff:
                    continue
                if iv["end_kind"]=="EVENT" and iv["end_max"] and iv["end_max"]<=cutoff:
                    continue
                possible.append(v)
                known_start=iv["start_max"] and iv["start_max"]<=cutoff
                known_end=(iv["end_kind"]=="OPEN_REVIEWED" or
                           (iv["end_kind"]=="EVENT" and iv["end_min"] and cutoff<iv["end_min"]))
                if known_start and known_end and cutoff<=v["coverage_through"]:
                    definite.append(v)
            if len(definite)!=1 or len(possible)!=1:
                return self._unknown(k,cutoff,knowledge,"AMBIGUOUS_OR_UNKNOWN_INTERVAL" if possible else "NO_KNOWN_VERSION",[v["record_id"] for v in possible])
            v=definite[0];iv=v["interval"]
            conflicts=[]
            for e in events:
                if e["record_id"] in {iv["start_event_id"],iv["end_event_id"]}:
                    continue
                # An earlier known event ending before this version's earliest
                # start cannot change it; unknown or overlapping event can.
                if e["date_max"] and iv["start_min"] and e["date_max"]<iv["start_min"]:
                    continue
                if e["date_min"] and e["date_min"]>cutoff:
                    continue
                self.event_checked(e["record_id"],c)
                conflicts.append(e["record_id"])
            if conflicts:
                return self._unknown(k,cutoff,knowledge,"UNRECONCILED_AMENDMENT_EVENTS",conflicts)
            return {"provision_key":k,"as_of":cutoff,"knowledge_as_of":knowledge,
                "status":"KNOWN_REVIEWER_ATTESTED_TEXT_VERSION","version":v,"legal_applicability":"NOT_DETERMINED",
                "publication_allowed":False}

    @staticmethod
    def _unknown(k,cutoff,knowledge,reason,candidates=()):
        return {"provision_key":k,"as_of":cutoff,"knowledge_as_of":knowledge,"status":"UNKNOWN",
                "reason":reason,"candidate_record_ids":list(candidates),"version":None,
                "legal_applicability":"NOT_DETERMINED","publication_allowed":False}

    def interval_qa(self):
        groups=defaultdict(list)
        issues=[]
        with closing(self.connect()) as c:
            for v in self.list("VERSION",conn=c):
                groups[v["provision_key"]].append(v)
                try:
                    self.version_checked(v["record_id"],c)
                except (ValueError,OSError,KeyError,TypeError,RuntimeError):
                    issues.append({"key":v["provision_key"],"type":"EVIDENCE_INTEGRITY_FAILURE","versions":[v["record_id"]]})
        for k, versions in groups.items():
            bounded=[]
            for v in versions:
                i=v["interval"]
                if i["start_precision"]!="EXACT" or i["end_kind"]=="UNKNOWN" or (i["end_kind"]=="EVENT" and i["end_precision"]!="EXACT"):
                    issues.append({"key":k,"type":"UNCERTAIN_INTERVAL","versions":[v["record_id"]]})
                    continue
                # Inclusive observed horizon -> exclusive date if not at max date.
                horizon=date.fromisoformat(v["coverage_through"]).toordinal()+1
                end=date.fromisoformat(i["end_min"]).toordinal() if i["end_kind"]=="EVENT" else horizon
                bounded.append((date.fromisoformat(i["start_min"]).toordinal(),min(end,horizon),v["record_id"]))
            frontier=None
            for start,end,vid in sorted(bounded):
                if frontier:
                    last_end,last_id=frontier
                    if start<last_end:issues.append({"key":k,"type":"OVERLAP","versions":[last_id,vid]})
                    if start>last_end:issues.append({"key":k,"type":"GAP","versions":[last_id,vid]})
                if frontier is None or end>frontier[0]:frontier=(end,vid)
        return {"versions":sum(map(len,groups.values())),"provisions":len(groups),"issues":issues,
                "status":"ISSUES_REQUIRE_REVIEW" if issues else ("REVIEWED_INTERVAL_CHECK_ONLY" if groups else "BLOCKED_NO_REVIEWED_VERSIONS"),
                "publication_allowed":False}
