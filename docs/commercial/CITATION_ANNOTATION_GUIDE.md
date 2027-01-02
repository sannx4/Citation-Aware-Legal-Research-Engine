# Day 031 — Citation annotation guide v1

## Objective

Record what the **source text** says, not what the annotator assumes about precedent. This schema supports exact spans, case names and reporters, actor, treatment, target, and proposition. No synthetic assertion is a real legal authority.

### Select approved sources

Only select PDF excerpts from an active, scope-approved internal release. Record PDF SHA-256, version ID, page index and exact native text offset. Use one excerpt per judgment in this first schema; family IDs group all related judgments, revisions and duplicates. Hold out entire families, not chunks. Include name-only, reporter-only, parallel reports, multiple citations, line wraps, OCR artifacts, short forms and lookalikes. For scanned pages without verified native text, review OCR separately; do not pass unverified OCR as native gold. Real corpus availability and independent legal review are currently pending.

### Span rules

- Exact half-open Unicode code-point offsets, relative to excerpt. Keep native whitespace, punctuation and line wraps inside the span. Include name parties and the connector, not introductory narration, terminal sentence punctuation or footnote numerals.
- Recognize separate atomic `CASE_NAME` and `REPORTER` spans. For a named citation followed by two reporters, mark all three separately. Keep distinct occurrences; no text-normalization offset guesses.
- For OCR, annotate visible source characters; do not fix a number by guessing. Ambiguous boundaries or mutilated records go to review.
- Do not label statutory section numbers, dates, page identifiers or prose lookalikes as case citations. Neutral-format IDs are only syntactic candidates, and running headers / own-case IDs require human review.
- Short-form references are separate from full name/reporter gold. Record exact observed reference, candidate antecedent, paragraph and quotation scope; abstain on competing or missing antecedents.

### Actor and treatment

Choose COURT, PARTY, QUOTED_AUTHORITY or UNKNOWN. Strong treatment is never solely implied by a keyword in a submission, quote, or surrounding sentence. Treatments: REFERRED_TO, FOLLOWED, RELIED_ON, APPROVED, DISTINGUISHED, DOUBTED, OVERRULED, DISAPPROVED, UNKNOWN. For strong treatment identify the supporting proposition span in this excerpt; if unsure, abstain. Do not infer legal validity from observations. Label target identity only with a recorded source evidence reference. The current extractor benchmarks atomic citation spans, not actor/treatment/proposition accuracy.

### Agreement and held-out procedure

1. Reviewer A and reviewer B independently annotate the same approved excerpt before sharing results.
2. Store both complete annotation sets, distinct reviewer identifiers and evidence references. The workbench reports exact span/actor/treatment/target/proposition disagreements.
3. An independent adjudicator reviews differences, records adjudication evidence and writes the final gold spans.
4. Record families and splits before tuning. Do not tune on held-out test data. The included synthetic fixture has train/dev/test regression partitions authored in this delivery, not a genuinely independent holdout. Actual two-reviewer agreement remains pending.
5. Run the benchmark. Precision counts exact predictions (including unalignable baseline predictions as false positives); recall counts exact annotated spans. Use per-stratum errors to repair development examples, then evaluate the independently held-out cohort once.

### Real JSONL contract

One JSON object per document. Do not use dummy entries or fake approvals. Fields:

| Field | Description |
|---|---|
| document_id | Actual active release document ID |
| family_id | Reviewer-assigned case/revision family, shared across related sources |
| synthetic | false for approved real gold |
| split | train / dev / test |
| strata | Nonempty list from name_only, reporter_only, parallel_reporters, ocr_artifact, multi_case, lookalike, short_form, line_wrap, ordinary |
| text | Exact native excerpt |
| text_sha256 | SHA-256 of UTF-8 excerpt |
| pdf_sha256, document_version_id | Active release member hash/version |
| page_index, page_start_char | Zero-based native page index and excerpt start |
| source_ref | Human source evidence reference |
| spans | Final adjudicated list of atomic spans |
| reviews | Two objects each with reviewer, evidence_ref and spans |
| adjudicator, adjudication_evidence_ref | Independent adjudication identity and evidence |

Each span has kind, start_char, end_char, text, actor, treatment, optional target_case_id and target_evidence_ref, optional proposition_span as [start,end]. Require target proof for non-null target, supporting proposition for strong treatment, and don't attach strong treatment to UNKNOWN actor. Evidence references are reviewer attestations, not independently certified approvals. Use `annotation-check --real --gold PATH` to validate against actual local release. Gold text must exactly match hash-verified native PDF excerpt. This version does not model each OCR-corrected layer; that needs additional evidence mapping before evaluation.
