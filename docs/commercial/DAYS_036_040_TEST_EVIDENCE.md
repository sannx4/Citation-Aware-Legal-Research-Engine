# Package verification evidence
Tested against cumulative Days 001–035 packages and original citation_treatment v1.6.0 in the isolated build workspace. 178 tests passed, including 33 newly added. User's prior Windows run had 145 tests, 144 passed and one optional Tesseract skip. Expect 178 total and one skip on Windows if Tesseract is still unavailable.

Authored synthetic test partition: 18 documents, 21 expected target groups:
- Joint exact target/actor/treatment baseline: 3 TP, 17 FP, 18 FN, F1 0.14634.
- Candidate: 19 TP, 2 FP, 2 FN, F1 0.90476.
- Judicial candidate baseline: 1 TP, 9 FP, 7 FN; candidate: 8 TP, 0 FP, 0 FN.
- Candidate polarity F1 0.90476; exact predicate offsets F1 0.94444.
- Two coordinated citation target span errors exposed; no unsafe candidate judicial predictions on this fixture partition.
- Reviewer status PENDING_TWO_REAL_REVIEWERS. No independent holdout or verified legal validity.
- The integration test for catalog uses a temporary synthetic PDF and simulated attestations inside a temporary directory only. It tests gates and byte matching, not legal identity or rights.

Default corpus audit without active release is intentionally BLOCKED. Real dataset remains on user machine; none was added or verified here.
