# Days 031–035 verification

Build environment: prior Days 001–030 installed alongside the user's provided citation_treatment v1.6.0 source (SHA-256 1477e2cc0d82715da689f091590236e0e89ab6b310da71155cbd4274aaa7c561). All 145 tests passed, including 37 new tests. Tesseract was available in the build environment; expect the existing optional real-engine test to skip if absent on Windows.

| Authored regression partition | Baseline TP | FP | FN | F1 | Candidate TP | FP | FN | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Dev (8 documents) | 7 | 6 | 7 | .5185 | 14 | 0 | 0 | 1.0 |
| Test (14 documents) | 14 | 2 | 8 | .7368 | 22 | 0 | 0 | 1.0 |

The test partition was authored during implementation, not independently held out. Actual legal gold annotations, two-reviewer agreement and real-corpus validation are pending. Baseline alignment is strict and unaligned outputs count as errors. Claims apply only to these tiny regression fixtures.

Short-form demo: 6/6 expected results; 1 antecedent candidate, 5 abstentions, zero verified case IDs.
Identity audit: 7 synthetic identity pairs, 2 true merges, 0 false merges, 2 missed merges/abstentions, 3 non-merges; precision 1.0, recall .5, F1 .6667; 5 pairs had at least one unresolved cluster. No verified legal identity claims.

No live fetching, approvals, OCR gold creation, production index refresh or canonical registry mutation.
