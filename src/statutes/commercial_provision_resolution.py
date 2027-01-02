"""Days 051–052: local hierarchy matches and evidence-bearing candidate graph.

Offsets refer to the input chunk or parser-row text, not verified PDF page offsets.
No output asserts legal applicability, equivalence, or publication permission.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import re

from src.ingestion.commercial_release import hash_value
from src.processing.commercial_evidence import digest
from src.statutes.commercial_statute_audit import sid, TOP, CHILD, partition_candidates
from src.statutes.commercial_statute_linker import link_text, provision_index, aliases, clause, SUFFIX

# Named child qualifiers, including the common "clause (a) of sub-section (2) of
# section 4" form. Unnumbered qualifiers require exactly one eligible child.
CHILD_NAME = r"sub[ -]?section|sub[ -]?clause|clause|explanation|proviso|illustration"
LABEL = r"\([A-Za-z0-9]+\)|[0-9]+|[IVXLCDM]+|first|second|third|fourth|fifth"
QUAL = re.compile(r"(?<!\w)(?:(?P<ordinal>first|second|third|fourth|fifth)\s+)?"
                  r"(?P<kind>" + CHILD_NAME + r")\b(?:[ \t]+(?P<label>" + LABEL + r"))?"
                  r"[ \t]+(?:of|to|under)[ \t]+(?:the[ \t]+)?", re.I)
SUFFIX_CHILD = re.compile(r"[ \t]*(?:,[ \t]*)?(?P<kind>explanation|proviso|illustration)\b(?:[ \t]+(?P<label>"+LABEL+r"))?", re.I)
SELF_ACT = re.compile(r"[ \t]+(?:of|under)[ \t]+(?:this|the present)[ \t]+(?:Act|Code|Sanhita|Constitution)\b", re.I)
DANGLING_QUAL = re.compile(r"(?i)\b(?:explanations?|provisos?|clauses?|sub[ -]?sections?|illustrations?)\b[^.;\n]{0,70}(?:of|to|under)\s+(?:the\s+)?$")
ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}
ORDINAL = dict(zip(("first", "second", "third", "fourth", "fifth"), ("1", "2", "3", "4", "5")))
ALLOWED = {
    "SECTION": {"SUBSECTION", "CLAUSE", "EXPLANATION", "PROVISO", "ILLUSTRATION"},
    "ARTICLE": {"SUBSECTION", "CLAUSE", "EXPLANATION", "PROVISO", "ILLUSTRATION"},
    "SUBSECTION": {"CLAUSE", "SUBCLAUSE", "EXPLANATION", "PROVISO", "ILLUSTRATION"},
    "CLAUSE": {"SUBCLAUSE", "EXPLANATION", "PROVISO", "ILLUSTRATION"},
    "SUBCLAUSE": {"EXPLANATION", "PROVISO", "ILLUSTRATION"},
    "EXPLANATION": {"CLAUSE", "SUBCLAUSE"},
    "PROVISO": {"CLAUSE", "SUBCLAUSE"},
    "ILLUSTRATION": set(),
}

def norm_number(value, kind=None):
    s = str(value).strip().strip("()").strip().upper()
    if kind in {"EXPLANATION", "PROVISO", "ILLUSTRATION"}:
        return ORDINAL.get(s.lower(), ROMAN.get(s, s))
    return s

def qualifiers(text, start):
    """Find contiguous named qualifiers immediately preceding the base reference."""
    stop = max(text.rfind(c, 0, start) for c in ".;!?\n") + 1
    stop = max(stop, start - 400)
    candidates = []
    for m in QUAL.finditer(text, stop, start):
        if m.end() == start:
            chain = [m]
            cursor = m.start()
            while True:
                previous = [p for p in QUAL.finditer(text, stop, cursor) if p.end() == cursor]
                if not previous:
                    break
                chain.append(previous[-1])
                cursor = previous[-1].start()
            candidates.append((cursor, chain))
    if not candidates:
        return start, [], bool(DANGLING_QUAL.search(text[stop:start]))
    a, chain = min(candidates, key=lambda x: x[0])
    steps = []
    for m in chain:  # root-nearest first
        kind = m["kind"].replace("-", "").replace(" ", "").upper()
        label = m["ordinal"] or m["label"]
        steps.append({"kind": kind, "number": norm_number(label, kind) if label else None,
                      "start_char": m.start(), "end_char": m.end(), "text": m.group()})
    return a, steps, bool(DANGLING_QUAL.search(text[stop:a]))

class Hierarchy:
    def __init__(self, rows, editions=()):
        self.rows = list(rows)
        self.audit = partition_candidates(self.rows)
        self.eligible = {r["provision_id"]: r for r in self.audit["eligible"]}
        self.top = provision_index(self.rows)
        self.children = defaultdict(list)
        self.editions = {sid(r["statute_id"]): r for r in editions}
        self.by_id = defaultdict(list)
        for r in self.rows:
            self.by_id[r["provision_id"]].append(r)
            if r["provision_type"] in CHILD:
                self.children[r.get("parent_provision_id")].append(r)

    def usable(self, row):
        return row["provision_id"] in self.eligible and not row.get("needs_review")

    def ancestry(self, row):
        # Only real legal parent links count; never infer via number or order.
        path = []
        seen = set()
        s = sid(row["statute_id"])
        while True:
            pid = row["provision_id"]
            if pid in seen or len(path) >= 32 or not self.usable(row) or sid(row["statute_id"]) != s:
                return None
            seen.add(pid)
            path.append(row)
            if row["provision_type"] in TOP:
                if len(self.top[s, row["provision_type"], str(row["number"]).upper()]) != 1:
                    return None
                return list(reversed(path))
            parents = self.by_id.get(row.get("parent_provision_id"), [])
            if len(parents) != 1 or row["provision_type"] not in ALLOWED.get(parents[0]["provision_type"], set()):
                return None
            row = parents[0]

    def identity(self, row):
        s = sid(row["statute_id"])
        path = self.ancestry(row)
        if path is None:
            return None
        edition = self.editions.get(s, {})
        ident = {"statute_id": s, "pdf_sha256": edition.get("pdf_sha256"),
                 "provision_id": row["provision_id"], "candidate_sha256": hash_value(row),
                 "hierarchy": [{"kind": x["provision_type"], "number": str(x["number"]),
                                "provision_id": x["provision_id"], "candidate_sha256": hash_value(x)} for x in path]}
        return {**ident, "candidate_version_id": hash_value(ident),
                "edition_state": edition.get("edition_state", "BLOCKED_UNVERIFIED_EDITION")}

    def resolve(self, statute, kind, number, steps):
        base = self.top.get((statute, kind, number), [])
        if len(base) != 1:
            return "UNRESOLVED_DUPLICATE_PARENT" if base else "UNRESOLVED_PARENT_MISSING", [], [r["provision_id"] for r in base]
        current = base[0]
        parent = self.identity(current)
        if not parent:
            return "UNRESOLVED_PARENT_REVIEW", [], [current["provision_id"]]
        path = [parent]
        for step in steps:
            allowed = ALLOWED.get(current["provision_type"], set())
            # Untyped parentheses can represent numeric clauses or subsections;
            # ambiguity between both is not resolved by a heuristic.
            kinds = {step["kind"]} if step["kind"] else allowed & {"SUBSECTION", "CLAUSE", "SUBCLAUSE"}
            matches = [r for r in self.children.get(current["provision_id"], []) if
                       r["provision_type"] in kinds and sid(r["statute_id"]) == statute and
                       (step["number"] is None or norm_number(r["number"], r["provision_type"]) == norm_number(step["number"], r["provision_type"]))]
            if len(matches) != 1:
                return ("PARTIAL_AMBIGUOUS_CHILD" if matches else "PARTIAL_MISSING_CHILD",
                        path, [r["provision_id"] for r in matches])
            candidate = matches[0]
            identity = self.identity(candidate)
            if not identity:
                return "PARTIAL_CHILD_REVIEW", path, [candidate["provision_id"]]
            current = candidate
            path.append(identity)
        return ("EXACT_LOCAL_NESTED_MATCH" if steps else "EXPLICIT_LOCAL_PROVISION_MATCH"), path, []

    def link(self, text, document_id, chunk_id, within_statute=None):
        states = {s: r["edition_state"] for s, r in self.editions.items()}
        rows = link_text(text, document_id, chunk_id, self.top, states)
        hits = aliases(text)
        result = []
        for old in rows:
            r = dict(old)
            r["legacy_mention_id"] = r.pop("mention_id")
            a, named, malformed = qualifiers(text, r["reference_start"])
            r["reference_start"] = a
            r["reference_text"] = text[a:r["reference_end"]]
            # Named prefixes applying to a multi-number list are ambiguous.
            if named and re.search(r"(?i)\band\b|\bor\b|[,/&]", text[old["reference_start"]:old["reference_end"]]):
                malformed = True
            body = r["text"]
            steps = []
            for m in re.finditer(r"\(([A-Za-z0-9]+)\)", body):
                x = r["start_char"] + m.start()
                y = r["start_char"] + m.end()
                steps.append({"kind": None, "number": m[1].upper(), "start_char": x, "end_char": y, "text": text[x:y]})
            steps += named
            end = r["reference_end"]
            suffix = SUFFIX_CHILD.match(text,end)
            if suffix:
                if re.search(r"(?i)\band\b|\bor\b|[,/&]", text[old["reference_start"]:end]):
                    malformed=True
                child_kind=suffix["kind"].upper()
                steps.append({"kind":child_kind,"number":norm_number(suffix["label"],child_kind) if suffix["label"] else None,
                              "start_char":suffix.start(),"end_char":suffix.end(),"text":suffix.group()})
                end=suffix.end()
                r["reference_end"]=end
                r["reference_text"]=text[a:end]
                if r["status"]=="UNRESOLVED_NO_EXPLICIT_ACT":
                    ca,cb=clause(text,(old["reference_start"],end),hits)
                    adjacent=[(x,y,s) for x,y,s,_ in hits if x>=end and x<=cb and SUFFIX.fullmatch(text[end:x])]
                    competing={s for x,y,s,_ in hits if ca<=x<=cb}
                    if len(competing)==1 and len({x[2] for x in adjacent})==1:
                        x,y,s=adjacent[0]
                        r.update(statute_id=s,explicit_act_span={"start_char":x,"end_char":y,"text":text[x:y]},
                                 edition_state=states.get(s,"BLOCKED_UNVERIFIED_EDITION"),status="SUFFIX_CHILD_WITH_EXPLICIT_ACT")
                    elif len(competing)>1:
                        r["status"]="UNRESOLVED_AMBIGUOUS_ACT"
            # Only explicit same-act wording is inherited from a source statute;
            # bare sections and "of the [unknown act]" remain unresolved.
            self_match = SELF_ACT.match(text, end) if within_statute else None
            if self_match and r["status"] == "UNRESOLVED_NO_EXPLICIT_ACT":
                ca, cb = clause(text, (old["reference_start"], end), hits)
                if not any(ca <= x <= cb for x, _, _, _ in hits):
                    s = sid(within_statute)
                    r.update(statute_id=s, explicit_act_span={"start_char": self_match.start(), "end_char": self_match.end(),
                            "text": self_match.group()}, edition_state=states.get(s, "BLOCKED_UNVERIFIED_EDITION"),
                             status="WITHIN_ACT_EXPLICIT_CONTEXT")
            status = r["status"]
            path = []
            rejected = []
            if malformed:
                status = "UNRESOLVED_UNSUPPORTED_CHILD_SYNTAX"
            elif r["statute_id"] and r["number"] and status not in {
                    "UNRESOLVED_AMBIGUOUS_ACT", "UNRESOLVED_RANGE", "UNRESOLVED_TYPE_MISMATCH"}:
                s, kind = r["statute_id"], r["provision_type"]
                if (s == "CONST_INDIA_1950") != (kind == "ARTICLE"):
                    status = "UNRESOLVED_TYPE_MISMATCH"
                else:
                    status, path, rejected = self.resolve(s, kind, r["number"], steps)
            # The prior grammar can stop before malformed trailing nested notation.
            if re.match(r"[ \t]*\(", text[r["end_char"]:]) and path:
                # Do not select a full child when an unparsed suffix is immediately attached.
                status = "PARTIAL_UNSUPPORTED_SUFFIX"
            target = path[-1] if path else None
            r["legacy_candidate_ids"]=r["candidate_ids"]
            r.update(schema_version=2, status=status, requested_hierarchy=steps,
                     matched_hierarchy=path, rejected_candidate_ids=rejected,
                     candidate_provision_id=target["provision_id"] if target else None,
                     candidate_sha256=target["candidate_sha256"] if target else None,
                     candidate_ids=rejected or ([target["provision_id"]] if target else []),
                     target_candidate_version_id=target["candidate_version_id"] if target else None,
                     complete_match=status in {"EXACT_LOCAL_NESTED_MATCH", "EXPLICIT_LOCAL_PROVISION_MATCH"},
                     legal_applicability="NOT_DETERMINED", publication_allowed=False, needs_review=True)
            r["mention_id"] = hash_value(r)
            result.append(r)
        return result

    def link_chunks(self, chunks):
        seen = set()
        for c in chunks:
            key = c["document_id"], c["chunk_id"]
            if key in seen:
                raise ValueError("duplicate_chunk_id")
            seen.add(key)
            yield from self.link(c.get("text", c.get("chunk_text")), *key)

    def graph(self):
        """Store unresolved references too. Graph edges are local candidates only."""
        for row in self.audit["eligible"]:
            src = self.identity(row)
            if not src or not isinstance(row.get("text"), str) or not row["text"].strip():
                continue
            for m in self.link(row["text"], row["statute_id"], row["provision_id"], sid(row["statute_id"])):
                dst = m["matched_hierarchy"][-1] if m["complete_match"] else None
                edge = {"schema_version": 1, "source": src, "target": dst,
                        "source_text_sha256": digest(row["text"]), "evidence_origin": "PARSER_ROW_TEXT",
                        "mention": m, "edge_status": "LOCAL_REFERENCE_CANDIDATE" if dst else "UNRESOLVED_REFERENCE",
                        "publication_allowed": False, "legal_applicability": "NOT_DETERMINED"}
                edge["edge_id"] = hash_value(edge)
                yield edge

def traverse(edges, source_version_id, max_depth=4, max_nodes=1000):
    if type(max_depth) is not int or not 0 <= max_depth <= 100 or type(max_nodes) is not int or not 1 <= max_nodes <= 100000:
        raise ValueError("invalid_traversal_budget")
    adjacency = defaultdict(set)
    for e in edges:
        if e["edge_status"] == "LOCAL_REFERENCE_CANDIDATE" and e["target"]:
            adjacency[e["source"]["candidate_version_id"]].add(e["target"]["candidate_version_id"])
    visited = {source_version_id}
    queue = deque([(source_version_id, 0)])
    truncated = False
    while queue:
        node, depth = queue.popleft()
        if depth >= max_depth:
            truncated |= bool(adjacency[node] - visited)
            continue
        for dest in sorted(adjacency[node]):
            if dest not in visited:
                if len(visited) >= max_nodes:
                    truncated = True
                    continue
                visited.add(dest)
                queue.append((dest, depth+1))
    return {"visited": sorted(visited), "truncated": truncated}
