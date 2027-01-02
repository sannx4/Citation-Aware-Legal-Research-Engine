# Day 049 — Parser identity-collision hotfix

Observed Windows run: `duplicate_key:CONST_INDIA_1950_CHAPTER_I`.
The prior parser QA treated PART/CHAPTER/SCHEDULE nodes, which can repeat across
parts or source occurrences, as globally unique legal candidate IDs. It then
failed before writing the audit. This patch changes only the commercial audit
and CLI, not the original parser or provisions JSONL.

- Inventory every original node; structural nodes are not subsection/clause gold units.
- Report repeated structural IDs separately, with source-line and row-hash evidence.
  A repeated heading is not automatically accepted as legitimate.
- Any legal or mixed ID collision and any repeated legal unit key (statute,
  type, number, parent ID) is reviewable; ambiguous rows are excluded from
  ordinary sampling and cannot be selected by gold ID or unit.
- Unknown types are reported as unclassified, not silently accepted.
- `parser_identity_issues.jsonl` retains each issue and occurrence (zero-based
  original JSONL row position, source range, SHA-256), with publication disabled.
- Counts and reviewed-sample accuracy are deliberately separate. No real gold
  labels still means BLOCKED_NO_GOLD_LABELS and null accuracy metrics.

Extract the archive into the existing repo (Days 001–050 must already be installed).
Then run:
```cmd
python -m unittest discover -s tests -p "test_commercial_049_hotfix.py" -v
python -m src.statutes.commercial_statute_ops parser-qa
python -m unittest discover -s tests -p "test_commercial_*.py" -v
```

Expected: 7 new regression tests; total 245 tests including one optional OCR
skip if Tesseract is absent. The local parser QA should write the review sample
and identity issue reports instead of failing on repeated Chapter I. Real
statute data remains unverified; resolving identity disagreements and edition
reviews is still required. No original data files are rewritten.
