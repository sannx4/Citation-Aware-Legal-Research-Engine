# Local identity and treatment review guide
No approval is implied by a public source, a PDF, a successful hash check or an example below. Do not fabricate reviewer names, evidence, dates, IDs or rights. Templates are schema descriptions, not records to import.

## Self-reporter evidence (one JSONL object per reviewed native span)
Start with header_candidates from the corpus-links audit. Only after reviewing the original source and native PDF context, copy a genuinely self-identifying reporter span and add:
- kind = SELF_REPORTER
- document_id and document_version_id (exact active release version)
- page_index (zero based), page_text_sha256, start_char, end_char (half-open Unicode code points), text (exact reporter substring)
- reviewer (actual reviewer), evidence_ref (actual retrievable review/evidence reference)
Accepted self-reporters are normalized and must match the native PDF page text and hash. Body citations must NOT be labeled as self-reporters. A header candidate is not automatically a self-reporter.

## Explicit authority/document link review (one JSONL object per reviewed authority)
- case_id, authority_sha256 (copy exact registry-derived fingerprint from audit)
- document_id, document_version_id (exact release catalog values)
- reviewer, evidence_ref (actual evidence for authority-to-document match)
The reviewer must compare actual authoritative identity evidence; a normalized title alone is insufficient. Reporter contradictions remain review conflicts rather than silent overrides.

## Treatment gold
One JSONL document/excerpt record per unique document_id:
- document_id, family_id, split (train/dev/test), synthetic = false; do not put versions/duplicates from one family across splits.
- source_ref, pdf_sha256, document_version_id, page_index, page_start_char (exact offset on approved release native page)
- text, text_sha256 (SHA-256 of UTF-8 text), events (adjudicated labels).
- reviews: two objects each with reviewer, evidence_ref, events; distinct actual reviewers.
- adjudicator (third person), adjudication_evidence_ref.
- Include both affirmed and non-affirmed treatments; select representative real positive and negative events, party arguments, nested quotes, OCR ambiguity, repeated authorities, multiple targets, and abstentions.
- Each event: target_start, target_end, target_text, actor (COURT/PARTY/QUOTED_AUTHORITY/UNKNOWN), treatment (REFERRED_TO/FOLLOWED/RELIED_ON/APPROVED/DISTINGUISHED/DOUBTED/OVERRULED/DISAPPROVED/UNKNOWN), polarity (NONE/AFFIRMED/NEGATED/CONDITIONAL/UNCERTAIN), predicate_start, predicate_end, predicate (or all three null). All offsets refer to the exact excerpt. Strong treatment needs an affirmed predicate and known actor. Optional target_case_id requires target_evidence_ref.
- If context is incomplete, mark unknown/uncertain; do not assume a quoted actor is current court.
- Review at the proposition level, with exact text and context; record uncertainties. This schema does not determine binding force, court hierarchy, legal validity or the effect of overruling.
- Use an independently selected locked test set and record version/hash before model changes. Supplied fixtures are authored regression examples only.

## Benchmark interpretation
Both baseline (existing v1.6.0) and candidate are compared to exact target-group + actor/treatment labels. A unique literal legacy atomic citation contained in one gold group is allowed to align to that group; repeated/ambiguous or malformed legacy predictions count as unaligned false positives. Equivalent parallel name/reporter results with the same label collapse within one group. The candidate must match exact group coordinates. Predicate and polarity metrics are candidate-only because legacy lacks reliable native offsets and polarity labels. Unsafe count includes unaligned and erroneous non-neutral COURT predictions; it is not an independently reviewed estimate of false judicial attribution. Full missing/extra rows are in the benchmark JSON.
