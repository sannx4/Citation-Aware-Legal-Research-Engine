# ADR-061 — Backend compatibility and relational projection

**Status:** Accepted for implementation of Days 061–063; not a public product
release. Original ingestion, parser, citation, temporal and statutory contracts
remain callable. No source-policy change, schema migration or real-data ingest
is authorized by this ADR.

## Context and decision

The validated earlier pipeline is CLI/JSONL/SQLite/PDF based, with immutable
release and review contracts. Introducing SQLAlchemy and PostgreSQL must be
additive. Use a modular Python backend rather than splitting this single-PC
project into many always-on services.

- Domain: framework-independent values, stable identifiers and fail-closed
  review state (`src/commercial_backend/domain.py`).
- Ports: narrow Protocol contracts for repository/serving adapters.
- Application: use cases depend on domain/ports only. `GateService` is a real
  local read path from a Day 060 result; it cannot flip publication flags.
- Adapters: read legacy files through `LocalGateRepository`; do not load
  arbitrary paths or mutate previous files. Actual CLI QA remains in
  `src/processing/commercial_phase2_gate.py`.
- Infrastructure: validated settings, engine and SQLAlchemy schema are
  independent of old `src/config.py`; no import-time I/O/connect.
- Future inbound API (Day 069) calls use cases via dependency injection.
  Future job workers (Days 075–076) handle CPU/blocking PDF, embedding, data
  and graph work off the request loop. Do not fake an async CPU API.
- PostgreSQL will be a normalized, versioned metadata/serving projection, not
  a replacement for original PDF/source evidence. Existing verified releases,
  source policy, crosswalk/history stores and manifests remain evidence
  authority. Redis is ephemeral coordination/cache, not a legal authority.
  No graph, broker, inference service or GPU resource is needed for this package.
- All foreign keys across tenant/dataset ownership are composite; this is
  structural integrity, **not** authentication, authorization, RLS or tenant
  read isolation. Later days implement actual access controls and migrations.
- Synchronous SQLAlchemy engine is intentional for schema init/probe. Async
  repositories and transaction ownership are Days 064–065, not completed here.

## Architecture

```mermaid
flowchart LR
    CLI[Existing CLI / QA pipeline] --> Originals[PDF / JSONL / SQLite evidence]
    CLI --> Gate[Phase 2 gate report + review pointers]
    Gate --> Adapter[Read-only local gate adapter]
    Adapter --> Port[Repository port]
    Port --> App[Application use case]
    App --> Inbound[Local CLI today / HTTP later]
    Originals -. reviewed load Day 066 .-> PG[(PostgreSQL projection)]
    Worker[Future bounded worker] -. reads release / writes job result .-> PG
    Worker -. job/cache only .-> Redis[(Redis)]
    PG -. future adapter .-> Port
    App --> Domain[Domain value contracts]
```

## Contracts and failure ownership

| Boundary | Input | Output | Failure / owner |
|---|---|---|---|
| Existing CLI → QA gate | root, explicit reviewed artifacts | command logs, hash manifest, review queue | missing/changed input or failed CLI; corpus QA |
| GateService → local adapter | validated 32-char run ID | immutable summary, blocked legal release | invalid path, missing or inconsistent result; backend |
| Future HTTP → application | authenticated scope and typed request | bounded response/error, evidence identifiers | authorization / timeout; API owner |
| Future worker → repository | immutable release/job ID, bounded task | idempotent result, retry/quarantine | worker interruption / duplicate; worker owner |
| Projection → originals | stable version IDs and source hashes | provenance-linked metadata | mismatched/revoked/unreviewed evidence; ingestion/reviewer |

A static AST dependency checker and a legacy file hash inventory run from
`python -m src.commercial_backend architecture-check`. Missing modules are
reported, not invented. `gate-summary --run-id <uuid>` consumes only completed
Day 060 reports. Real legacy CLI regression is the Day 060 run itself.

## Schema contract

```mermaid
erDiagram
    TENANT ||--o{ DATASET : owns
    DATASET ||--o{ SOURCE : scopes
    SOURCE ||--o{ DOCUMENT : supplies
    DOCUMENT ||--o{ DOCUMENT_VERSION : versions
    DOCUMENT_VERSION ||--o{ CHUNK : contains
    DOCUMENT_VERSION ||--o{ PAGE_SPAN : anchors
    CHUNK ||--o{ CHUNK_PAGE_SPAN : links
    PAGE_SPAN ||--o{ CHUNK_PAGE_SPAN : links
    DATASET ||--o{ AUTHORITY : identifies
    DOCUMENT_VERSION ||--o{ CITATION : mentions
    CHUNK o|--o{ CITATION : locates
    AUTHORITY o|--o{ CITATION : candidate_target
    CITATION ||--o{ TREATMENT_EVENT : observation
    DATASET ||--o{ STATUTE : scopes
    STATUTE ||--o{ STATUTE_EDITION : has
    DOCUMENT_VERSION ||--o{ STATUTE_EDITION : source
    STATUTE ||--o{ PROVISION : identity
    PROVISION o|--o{ PROVISION : parent
    PROVISION ||--o{ PROVISION_VERSION : versions
    STATUTE_EDITION ||--o{ PROVISION_VERSION : evidence_edition
    PROVISION_VERSION ||--o{ PROVISION_VERSION_SPAN : cites
    PAGE_SPAN ||--o{ PROVISION_VERSION_SPAN : anchors
    MAPPING ||--o{ MAPPING_MEMBER : side_members
    PROVISION_VERSION ||--o{ MAPPING_MEMBER : version_bound
```

18 tables use original upstream document, chunk, authority, provision, version,
and mapping IDs rather than renumbering them. The database namespaces these IDs
by tenant/dataset, then document/version or statute/provision as appropriate.

- Decision/source date ranges are inclusive uncertainty bounds; unknown
  values remain SQL NULL, distinct from filing year. Statute effective dates
  use exact start/inclusive, optional end/exclusive; year-only/unknown is not
  converted to a day. Knowledge timestamps and availability are distinct.
- Same-dataset references, chunk/page spans, parent ownership, edition
  references, mapping sides, duplicate PDF versions, review evidence references
  and no-publication/no-automatic-effect gates are enforced in DDL.
- PostgreSQL DDL compilation and SQLite FK/CHECK probe are separate from
  actual PostgreSQL engine behavior. Explicit local PostgreSQL probe performs
  synthetic writes in an outer transaction then rolls back.
- Legal equivalence, edition verification, crosswalk cardinality (split/merge),
  whole graph cycles, interval overlaps across rows, page offset bounds versus
  actual PDF text and full SHA hex validation remain in original review/import
  contracts; this initial DDL does not pretend to enforce them all. Existing
  history QA is required. Cross-row temporal exclusion constraints,
  migrations, RLS, true immutable storage privileges and production controls
  are not implemented yet. Database owner is privileged in this dev profile.
