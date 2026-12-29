# Days 001–010 — local intake foundation

These are the first ten tasks from the commercial roadmap. Mark actual checks only after running locally.

### Day 001 — Baseline and compatibility freeze

- [ ] **Implementation:** Inventory current manifest, corpus registry, chunk, citation, date and statute artifacts; hash inputs and record missing files without changing them.
- [ ] **Acceptance / QA:** Run commercial intake baseline and verify legacy manifest hashes remain identical.
- **Deliverable:** `data/processed/commercial/baseline.json`
- **Git checkpoint:** `git commit -m "commercial day 001: baseline-and-compatibility-freeze"`
- **Actual progress:** Pending verification.

### Day 002 — Source approval register

- [ ] **Implementation:** Create source-by-source policy with pending-by-default status, separate research/commercial scopes, reviewed evidence and expiry; document who can approve.
- [ ] **Acceptance / QA:** Pending, denied, expired, mismatched-scope and unapproved hosts are blocked before reading PDFs.
- **Deliverable:** `data/raw/commercial_source_policy.csv`
- **Git checkpoint:** `git commit -m "commercial day 002: source-approval-register"`
- **Actual progress:** Pending verification.

### Day 003 — Canonical manifest validation

- [ ] **Implementation:** Validate the current manifest columns, stable document IDs, PDF basenames, metadata years and optional SHA-256; reject conflicting IDs; relocate old Windows paths only inside raw corpus.
- [ ] **Acceptance / QA:** Bad paths, malformed CSV and conflicting IDs fail explicitly; valid manifest rows are retained.
- **Deliverable:** `validation.json; manifest_rejections.csv`
- **Git checkpoint:** `git commit -m "commercial day 003: canonical-manifest-validation"`
- **Actual progress:** Pending verification.

### Day 004 — Content-addressed PDF archive

- [ ] **Implementation:** Stream approved PDFs into temporary files, enforce size/page limits, validate PDF signature and parseability, calculate SHA-256 and atomically publish under hash path.
- [ ] **Acceptance / QA:** HTML masquerading as PDF, encrypted/invalid PDF and mismatched hashes cannot enter the ready set.
- **Deliverable:** `data/processed/commercial/objects/`
- **Git checkpoint:** `git commit -m "commercial day 004: content-addressed-pdf-archive"`
- **Actual progress:** Pending verification.

### Day 005 — Durable ingestion ledger

- [ ] **Implementation:** Use transactional SQLite runs, jobs and version records; fingerprint manifest and policy; support resume with same inputs and limits.
- [ ] **Acceptance / QA:** Missing file can be restored and retried; changed manifest cannot resume old run; completed jobs are not repeated on resume.
- **Deliverable:** `intake.sqlite3`
- **Git checkpoint:** `git commit -m "commercial day 005: durable-ingestion-ledger"`
- **Actual progress:** Pending verification.

### Day 006 — Approval-gated local intake

- [ ] **Implementation:** Bind source authorization to each manifest row before local byte access; produce explicit READY, UNCHANGED, BLOCKED, REVIEW and FAILED decisions.
- [ ] **Acceptance / QA:** Default policy approves nothing; research permission cannot silently authorize commercial ingestion; no network access in this module.
- **Deliverable:** `intake_results.csv`
- **Git checkpoint:** `git commit -m "commercial day 006: approval-gated-local-intake"`
- **Actual progress:** Pending verification.

### Day 007 — Duplicate and revision review

- [ ] **Implementation:** Detect identical hashes under multiple document IDs, changed bytes under existing IDs and source collisions; preserve original current version; queue uncertain cases.
- [ ] **Acceptance / QA:** Exact duplicates and revisions do not auto-merge or become ready; repeated identical bytes remain idempotent.
- **Deliverable:** `version_registry.csv`
- **Git checkpoint:** `git commit -m "commercial day 007: duplicate-and-revision-review"`
- **Actual progress:** Pending verification.

### Day 008 — Legacy processor bridge and coverage

- [ ] **Implementation:** Export compatible manifest plus hash and coverage reports; recheck scope and object hashes; invoke existing processor with isolated paths, preserving canonical files.
- [ ] **Acceptance / QA:** Existing processor reads one synthetic approved PDF and writes structured JSON only within run-specific folder.
- **Deliverable:** `manifest_ready.csv; coverage.csv; bridge_summary.json`
- **Git checkpoint:** `git commit -m "commercial day 008: legacy-processor-bridge-and-coverage"`
- **Actual progress:** Pending verification.

### Day 009 — Synthetic corpus throughput benchmark

- [ ] **Implementation:** Generate 1,000 distinct one-page synthetic PDFs in a temporary directory, run intake twice and measure throughput, repeat behavior and storage count.
- [ ] **Acceptance / QA:** All first-run fixtures ready; all second-run fixtures unchanged; no fixture enters real corpus; report labels synthetic data.
- **Deliverable:** `synthetic_benchmark.json`
- **Git checkpoint:** `git commit -m "commercial day 009: synthetic-corpus-throughput-benchmark"`
- **Actual progress:** Pending verification.

### Day 010 — Intake regression and handoff

- [ ] **Implementation:** Run unit and integration suite against existing processor; document blocked source approvals, Windows commands, review queues and exit codes; stage only added files.
- [ ] **Acceptance / QA:** All intake-specific tests pass; zip does not overwrite any tracked source; real-data run remains pending until authorized.
- **Deliverable:** `tests/test_commercial_intake.py; docs/commercial/README_DAYS_001_010.md`
- **Git checkpoint:** `git commit -m "commercial day 010: intake-regression-and-handoff"`
- **Actual progress:** Pending verification.

