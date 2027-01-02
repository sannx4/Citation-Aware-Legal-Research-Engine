# Days 060–063 — Package verification evidence

## Cumulative regression (preparation environment)

On 2027-01-02, the previous commercial implementation snapshots (Days 001–059
including Day 049 hotfix) were overlaid with the new additive files in an
isolated scratch copy, with the backend dependencies available.

Command: `python -m unittest discover -s tests -p "test_commercial_*.py" -v`

- Previously reported Windows baseline: 304 run; 303 passed; 1 optional skip.
- Actual new Linux run: 334 run; 334 passed; 0 skipped; 0 failures/errors.
- New tests in this batch: 30, all passed.
- The actual optional Tesseract test passed here. The user's Windows install
  may still skip it until Tesseract is available.
- The 334 count requires the optional backend dependencies. Running in
  the original ML venv without those dependencies can legitimately skip
  backend-specific tests; run the new tests with the dedicated backend venv.

## Day 060 integration

Command: `python -m src.processing.commercial_phase2_gate`

The command reran the cumulative regression (334 passed), then attempted
the real-artifact QA CLIs. It generated its report, empty review manifest,
frozen before/after hashes and per-command logs. Exit code 2,
`BLOCKED_PHASE2_RELEASE`, 0 verified legal links, 0 independent reviews,
and no legal accuracy measurement. Nine real-artifact QA commands failed
because the scratch snapshot lacks the Windows corpus and some original
legacy modules. Prior QA also initialized two absent local SQLite stores;
the gate detected those new input files and blocked. This is not a
successful real-corpus QA run. Re-run against the complete Windows project
and inspect the review queue. No source rights or legal validity certified.

## Day 061

Command: `python -m src.commercial_backend architecture-check`

Static layer check: zero dependency violations. Compatibility status
`COMPATIBILITY_REVIEW_REQUIRED` in the scratch snapshot, which lacks
`citation_resolver.py` and `statute_parser.py`. Both should already
exist in the user's original project.

## Day 062

Settings and secret handling tests passed. Compose YAML parsed with the two
expected services and profiles. Docker is unavailable in the preparation
environment; actual image pulls, container health, restart and service
connectivity have not been verified. Do not mark Day 062 live acceptance
complete until those commands succeed on Windows.

## Day 063

PostgreSQL-dialect DDL compiled for all 18 SQLAlchemy tables. The 18-check
constraint probe and schema introspection passed against SQLite in isolated
synthetic tests. The actual PostgreSQL startup attempt in the preparation
environment failed because creating Unix sockets was not permitted.
Live PostgreSQL constraint and rollback verification remain pending.
Neither a migration framework nor real-data import is claimed in this batch.

Use the Windows commands in DAYS_060_063.md and record actual results in the
four progress files. Only commit sanitized source, tests and documentation.
