# Review data contracts — not prefilled approvals
Use real source/role/identity evidence. Keep all actual input outside tracked source.
JSONL = one JSON object per line; UTF-8. These are field specifications, not
review records; no placeholders may be treated as completed reviews.

## Temporal gold (Day 046)
Run `python -m src.statutes.commercial_statute_ops temporal-benchmark --scope research --release-id RELEASE_ID --gold PATH.jsonl`.
One row per reference query: query_id unique, scope, release_id, synthetic false,
stratum, as_of and knowledge_as_of (ISO dates), expected_status
(OBSERVATION_SNAPSHOT_ONLY or RELEASE_NOT_AVAILABLE_AT_KNOWLEDGE_CUTOFF),
expected_observations (array of Day 041–045 TREATMENT or HISTORY review objects
with exact native evidence), reviewers (two distinct objects with reviewer
and evidence_ref), adjudicator (distinct from those two), adjudication_ref.
The labels should be created independently of the ledger predictions, including
absent expected events, disputed histories, missing dates, party statements,
positive/doubted/distinguished/negative claims and separate cutoff scenarios.
See TEMPORAL_REVIEW_GUIDE.md for exact native span schema.
A row may have empty expected observations; this never implies good law.
Identity and evidence references are attestations; this code is not reviewer
authentication or external provenance certification.

## Review queue (Day 047)
Run review-queue to create immutable issues keyed by source artifact path,
artifact SHA-256, zero-based row index, row hash and reasons. The resulting
report lists issue_id, state, latest_decision_id, and full history.
To record an actual reviewer decision, provide a JSON object containing
previous_id (null for first decision or exact latest_decision_id),
reviewer, evidence_ref, notes, action, optional proposed_values.
Actions: PROPOSE_CORRECTION, REJECT_CANDIDATE, DEFER, REOPEN,
CONFIRM_OBSERVATION. Then run:
```bat
python -m src.statutes.commercial_statute_ops review-decide --issue-id ISSUE_ID --decision PATH.json
```
No decision applies to legacy source bytes or grants publication.

## Statute edition registry (Day 048)
Run edition-audit with --edition-reviews PATH.jsonl. Each row requires
statute_id, pdf_sha256, reviewer, edition_label, official_source_evidence_ref,
rights_evidence_ref, source_url (HTTPS), completeness_evidence_ref,
numbering_evidence_ref, enactment_evidence_ref, edition_kind (ENACTED_TEXT,
CONSOLIDATED_TEXT, HISTORICAL_ENACTED_TEXT), complete (true), enactment_date
(ISO or null plus enactment_date_unknown_reason), observed_max_numeric
(integer equal to observed local parser maximum), edition_span, numbering_span
(separate exact native PDF evidence), draft_disposition_ref if possible draft.
Compare enacted/edition source independently; review BNSS numbering discrepancy
against the actual source before submitting. Never assert official status from
a parser count or filename. A local accepted attestation remains unpublished.

Native statute span: page_index zero-based, pdf_sha256, page_text_sha256
(SHA-256 of UTF-8 exact PyMuPDF page.get_text("text")), start_char and end_char
(zero-based half-open offsets), text (exact slice). Use the exact PDF bytes
under data/raw/statutes, not the parser-normalized text. Native extraction may
be unreliable for scanned/complex layouts; flag for OCR/manual review rather
than invent a span.

## Parser gold (Day 049)
Run parser-qa to create parser_review_sample.jsonl. Review actual source
pages, including omissions, repeals, footnotes and headings. Real labels are
not shipped. Run parser-qa --gold PATH.jsonl --edition-reviews PATH.jsonl once
reviewed. Each gold row: statute_id, pdf_sha256, reviewer, evidence_ref,
independent_reference, synthetic false, candidate_id (null for a missing
prediction), candidate_sha256 (required if candidate_id exists),
expected_present boolean, provision_type, number, parent_provision_id
(null for top-level), optional heading_span, body_spans (nonempty array of
exact native statute spans, in document order). For expected_present false,
provide existing candidate_id and source spans that establish the mistake.
For absent predictions provide independent unit identity, not guessed
candidate ID. Exact body/heading comparison normalizes whitespace only;
footnote contamination or incorrect content boundary is a mismatch.
Precision and coverage are reported for labelled samples, not the whole corpus.
To measure missing predictions choose independent source units outside the
candidate sample. Verify reviewer decisions before any changes to production data.

## Link QA (Day 050)
Run link-qa; optionally pass --edition-reviews. Output includes every detected
reference (including unresolved), exact raw chunk offsets, chunk text hash,
selected explicit Act span, candidate IDs and candidate hash. Ranges and
subsections are held for later resolution. The CSV uses local candidate
provision_id, status and review/publication flags; prior CSV and JSONL
contracts are not modified. No legal applicability inferred from matching
section number or legacy provision_status. False positives and abstentions
must be reviewed on real annotated chunks.
