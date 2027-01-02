# Day 064 — Transactional PostgreSQL migration and forward recovery

## Design and boundaries

- Revision 064_baseline: immutable frozen SQL DDL, 18 existing legal tables.
  Empty schema creates them; existing schema must match exactly. A partial
  or modified schema blocks without a blind `stamp`.
- Revision 066_intake: additive provenance tables; old schema unchanged.
  `commercial_load_run` links a snapshot to a tenant/dataset,
  `commercial_load_input` fingerprints artifacts, and
  `commercial_load_row` records source row, digest, identity, disposition,
  raw candidate payload, and reported review state. Raw corpus remains private.
- Alembic revision and structural checks run inside the same PostgreSQL
  transaction with a transaction-scoped advisory lock. Do not initiate
  migration or loader concurrently. A failure aborts the transaction.
- Schema comparison creates and drops an isolated temporary reference schema
  using immutable DDL in the same transaction. Check uses DDL privileges,
  but persistent objects/contents are not changed.
- Downgrades deliberately raise. Destructive historical rollback is not
  allowed; an approved additive repair revision or a tested recovery in a
  separate restored environment is the policy. No drop/recreate/stamp fix.
- Before future revisions use expand -> compatible backfill -> verified
  cutover -> contract only after consumer inventory and retention review.

## Before executing

Ensure Docker services are healthy, dedicated database is correct, no other
migration/import runs. Verify the project data remains ignored. Check Git
diffs; no credentials or raw corpus in Git. If there is valuable database
content, take a protected backup and verify recovery before upgrading.
Example local snapshot using the existing container environment (the
password is not printed or placed in command arguments):

```cmd
docker compose --env-file data\processed\commercial\backend_env\local.env -f infra\commercial_backend\compose.yaml --profile backend exec -T postgres pg_dump -U legal_backend -d legal_commercial_dev --format=c --file=/tmp/lre-before-064.dump
docker compose --env-file data\processed\commercial\backend_env\local.env -f infra\commercial_backend\compose.yaml --profile backend cp postgres:/tmp/lre-before-064.dump data\processed\commercial\backend_env\lre-before-064.dump
```

Use a unique backup name for subsequent backups. Protect and retain only as
authorized, verify archive contents using pg_restore --list in the container,
and test restore into a separate isolated database (not the live database).
The copied file is private and must not be staged. This runbook provides
recovery procedure, not proof a backup or restore was executed.

## If upgrade fails

1. Save the sanitized terminal error and inspect Docker health.
2. Run the old schema-check and guarded migration check. Check may report
   MIGRATION BLOCKED if revision is not head; this is expected after a failed
   initial transaction. Do not stamp, run destructive DDL, or delete volumes.
3. If connection failed, restart the local service and rerun guarded upgrade
   after confirming no concurrent operations. Transaction boundaries make a
   retried successful committed head idempotent.
4. If catalog drift, stop. Document actual schema definitions privately,
   compare to frozen baseline, review contents/constraints; design a reviewed
   forward repair revision, test on a restored copy, then execute.
5. If an incident requires a restore, restore the pre-upgrade dump into a
   separate approved database, validate schema/row checksums and application
   behavior, obtain signoff before any switchover. Never overwrite the working
   database as a default troubleshooting action.

## Acceptance

Fresh and adopted database schemas must yield identical catalog checksums;
the existing baseline fixture is retained. Integration tests inject failure
mid-revision and verify no partial schema/marker remains. Also test schema
drift with no stamp. Real backup/restore exercise and production privilege
hardening remain later milestones.
