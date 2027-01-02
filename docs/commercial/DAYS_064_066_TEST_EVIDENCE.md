# Days 064–066 — Preparation test evidence

Date: 2027-01-02. Isolated previous commercial implementation snapshots,
Linux Python 3.12, SQLAlchemy 2.0.46, psycopg 3.2.13, Alembic 1.16.5,
temporary live PostgreSQL 16.2 server (loopback only, scratch database).
This was not the user's Windows Docker database or their actual corpus.

## Final cumulative regression

Command: python -m unittest discover -s tests -p "test_commercial_*.py" -v
with LEGAL_COMMERCIAL_LIVE_TESTS=1 and backend dependencies installed.

- **353 tests run, 353 passed, 0 skips, 0 failures/errors.**
- 334 prior tests; 19 additional tests (14 offline + 5 live).
- The optional Tesseract test passed here; Windows may still skip it.
- Live test schemas were individually generated and dropped at test cleanup.

## Day 064

Actual public scratch Day 063 schema-init -> migration upgrade ->
migration check -> old schema-check succeeded. 18 original tables
retained, 3 additive intake tables, Alembic head 066_intake.
Fresh and adopted database test matched catalog checksums and retained
the original fixture row. Drift and injected failure tests rejected
unsafe changes without partial persistent tables or version stamp.

Observed scratch PostgreSQL 16.2 catalog checksums:
- baseline: 12c4c48f763cd2a6b89d8ed179dada84a9f76533e8a5b08fd5e7fef4ff9c06ad
- intake: 98260c87891244c7a81acc113f2e6c934106e56f18fef96cbd77a03fbb7352d8

Cross-version catalog rendering can differ. The guard compares against a
reference schema generated on the same server, not a hardcoded checksum.

## Day 065

Live PostgreSQL test: bounded single-query document list; separate scope
returns no rows; paired citation/treatment transaction commits; invalid
actor causes atomic rollback; cancellation before commit rolls back and
returns the connection to the pool. Query plan sample of fictional scope:
Limit -> Incremental Sort -> Nested Loop -> Index Scan(s).
The repository_ops plan command emitted PostgreSQL EXPLAIN JSON.
No production throughput claim or network-facing authorization.

## Day 066

Actual separate fictional fixture CLI: plan -> load -> identical load ->
scoped document read -> EXPLAIN. 11 input files, 17 row records:
9 PROJECTED, 1 DUPLICATE, 5 QUARANTINED, 2 STAGED_ONLY. Two local document
versions, one chunk, one candidate citation + treatment, one authority,
two provision versions. Identical repeat returned UNCHANGED with same
run ID and dataset ID. Synthetic forced interruption in integration test
left zero load runs and zero document rows before successful restart.
Reported review status remains raw, no verified target, no legal effect.
Input change/stale gate checks fail closed. Fixture files are not real
legal documents; fake PDF bytes test hashing only. No user's actual
corpus was accessed or imported in this test.

## Local verification remaining

Run migration and opt-in tests on Windows PostgreSQL 16.11. Execute plan
against the actual 56-document / eight-statute legacy corpus, review
quarantine and candidate counts, then import and repeat only if authorized.
Record actual report IDs, test counts and hashes. Production migration
restore exercise, security/RLS, independent legal review and commercial
authorization remain pending.
