# Days 001–010 — verification evidence

## Executed in the delivery environment

- Python 3.12.16, PyMuPDF 1.26.6; Linux test environment.
- Unit/integration tests: **33 passed**. The fixture integration test used the actual
  existing `src/processing/process_corpus.py` fetched from GitHub commit
  `c912c018a48240793729289fffa9c41393ef3e05` in a temporary test harness;
  that existing file is not included in the ZIP.
- Checked actual committed `data/raw/manifest_deduped.csv`: 56 valid records,
  zero malformed rows, 56 blocked by default policy. A local intake run
  with the pending policy produced 0 exported rows and expected exit code 2.
  No actual source PDF bytes were accessed in that run.
- Synthetic PDF throughput benchmark: 1000 generated one-page PDFs;
  first pass 1000 READY, repeat pass 1000 UNCHANGED.
  First intake took 0.724 s; repeat intake took
  0.678 s (fixture creation 1.63 s).
  Timing is illustrative for tiny temporary test files and this hardware only,
  not a real corpus throughput estimate. Fixtures were deleted by the benchmark.
- Manifest hash, original output isolation, source scope and archive tamper checks passed.

## Test output

```text
test_actual_processor_isolated (test_commercial_intake.IntakeTests.test_actual_processor_isolated) ... ok
test_approval_evidence_required (test_commercial_intake.IntakeTests.test_approval_evidence_required) ... ok
test_baseline_readonly (test_commercial_intake.IntakeTests.test_baseline_readonly) ... ok
test_casefold_cross_run_collision (test_commercial_intake.IntakeTests.test_casefold_cross_run_collision) ... ok
test_casefold_manifest_collision (test_commercial_intake.IntakeTests.test_casefold_manifest_collision) ... ok
test_changed_bytes_review (test_commercial_intake.IntakeTests.test_changed_bytes_review) ... ok
test_domain (test_commercial_intake.IntakeTests.test_domain) ... ok
test_duplicate_review (test_commercial_intake.IntakeTests.test_duplicate_review) ... ok
test_expiry (test_commercial_intake.IntakeTests.test_expiry) ... ok
test_export_and_bridge_checks (test_commercial_intake.IntakeTests.test_export_and_bridge_checks) ... ok
test_filename_mismatch (test_commercial_intake.IntakeTests.test_filename_mismatch) ... ok
test_future_approval (test_commercial_intake.IntakeTests.test_future_approval) ... ok
test_hash_mismatch (test_commercial_intake.IntakeTests.test_hash_mismatch) ... ok
test_html_disguised_as_pdf (test_commercial_intake.IntakeTests.test_html_disguised_as_pdf) ... ok
test_idempotent (test_commercial_intake.IntakeTests.test_idempotent) ... ok
test_identical_manifest_repeated (test_commercial_intake.IntakeTests.test_identical_manifest_repeated) ... ok
test_legacy_windows_path (test_commercial_intake.IntakeTests.test_legacy_windows_path) ... ok
test_malformed_filename (test_commercial_intake.IntakeTests.test_malformed_filename) ... ok
test_malformed_id (test_commercial_intake.IntakeTests.test_malformed_id) ... ok
test_manifest_conflicts (test_commercial_intake.IntakeTests.test_manifest_conflicts) ... ok
test_missing_host_url (test_commercial_intake.IntakeTests.test_missing_host_url) ... ok
test_missing_retry_resume (test_commercial_intake.IntakeTests.test_missing_retry_resume) ... ok
test_path_traversal (test_commercial_intake.IntakeTests.test_path_traversal) ... ok
test_pending_blocks_before_archive (test_commercial_intake.IntakeTests.test_pending_blocks_before_archive) ... ok
test_resume_different_inputs_rejected (test_commercial_intake.IntakeTests.test_resume_different_inputs_rejected) ... ok
test_same_host_https (test_commercial_intake.IntakeTests.test_same_host_https) ... ok
test_scope_separate (test_commercial_intake.IntakeTests.test_scope_separate) ... ok
test_size_limit (test_commercial_intake.IntakeTests.test_size_limit) ... ok
test_synthetic_benchmark (test_commercial_intake.IntakeTests.test_synthetic_benchmark) ... ok
test_tampered_archive (test_commercial_intake.IntakeTests.test_tampered_archive) ... ok
test_tampered_export (test_commercial_intake.IntakeTests.test_tampered_export) ... ok
test_truncated_pdf (test_commercial_intake.IntakeTests.test_truncated_pdf) ... ok
test_windows_reserved_names (test_commercial_intake.IntakeTests.test_windows_reserved_names) ... ok

----------------------------------------------------------------------
Ran 33 tests in 0.197s

OK
```

## Not yet verified

The ZIP was built against the inspected GitHub baseline, not your uncommitted
Windows workspace. Actual Windows execution, real PDF intake under authorized
source policies, source rights/edition verification, OCR quality, real revision
adjudication, high-volume production operation and commercial deployment remain
to be tested or implemented. No 1,000-judgment real-corpus milestone is claimed.
