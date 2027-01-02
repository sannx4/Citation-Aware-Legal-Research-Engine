# Days 067–071 — authoring-environment evidence and limitations

**Environment:** Python 3.12, disposable Linux PostgreSQL 16.2 with pgvector
0.6.2. Existing Day 064–066 fixture schema and fixture corpus only. The
actual Windows user's Docker service, raw legal corpus and Git checkout
were not accessed or modified by this authoring run.

## Observed evidence

- 16 new tests: 12 offline + 4 live against local PostgreSQL with pgvector;
  all passed, no skips when optional vector flag enabled.
- Final full regression after memory sampling/pool PID/fixture verification refinements: 369 tests passed in 38.096 seconds, no reported skips or failures.
- Actual HTTP service started on localhost through Uvicorn, live/ready
  returned 200, anonymous denied, two fixture documents retrieved, signed
  ticket download hash matched, invalid pagination produced structured
  error. Test corpus archived 2 versions with two new objects, repeat
  produced zero new objects and two reused. Source PDFs were synthetic.
- Service role audit: 17 dataset-scoped core tables RLS-enabled,
  five core tables SELECT granted. Two-tenant adversarial SQL tests:
  unfiltered read yields only own tenant rows, explicit cross-tenant
  guesses denied, same pooled backend PID cleared scope between transactions,
  unauthorized UPDATE fails. Tests cover role scope, not compromised DB
  credentials or a hostile database administrator.
- RLS migration and optional vector schema did not change Day 066 catalog
  baseline/intake checksums; guarded migration check remained at 066_intake.
- Verified PyJWT signature/issuer/audience/expiry/JTI checks using isolated
  RSA fixture issuer; tampered/forged/mismatched tokens fail, revoked tokens
  denied. Secure cookie and CSRF tested via HTTPS TestClient, not a real
  TLS deployment.
- OpenAPI canonical snapshot and in-repo versioned generator matched.
  Mutated DocumentItem title schema produced different TS types. TestClient
  validated actual response against Pydantic model; live HTTP smoke
  checked the API response and hash.
- S3 adapter fake-client test checked conditional write and byte integrity;
  no live bucket or cloud credentials used.
- Vector benchmark, 256 vectors, 8 dimensions, 8 queries, k=10:
  Python exact top-k equals pgvector exact top-k; HNSW recall@10 1.0,
  HNSW index disk footprint 98,304 bytes on temporary table. One run sampled
  backend allocation around 2.19 MB before build and 2.43 MB after build.
  Approx. 0.63 ms exact versus 0.70 ms ANN in the final small run; this does not
  establish a speedup, production recall, whole-server memory or peak RSS.
  FAISS was not installed in the authoring interpreter, so direct FAISS
  parity is optional and pending user validation. No real embeddings
  generated or indexed.

## Pending / intentionally bounded

- Windows installation, real local archive linkage, local service smoke
  and optional separate pgvector image pull need user verification.
- Real OIDC provider discovery/login and automated key rotation; current
  adapter supports trusted JWKS exports and local fixture only. Browser
  BFF and durable distributed session storage are not implemented.
- TypeScript compilation and actual Next.js/BFF integration pending.
- S3 live smoke, IAM/lifecycle/retention review, and direct cloud access
  deliberately excluded from local profile.
- New vector profile image tagged, not digest pinned; optional actual real
  corpus migration not performed. ANN index not created on live vectors.
- Role policy denies all domain writes at DB service layer for this
  read-only batch. Owner/admin/researcher/viewer matrix defined but future
  authorized review mutation routes not exposed; private service role
  must not be shared with external callers.
- 573 source row quarantines and legal review remain pending. No
  independently verified legal links or commercial publication approval.
- Previous batch Windows selector loop hotfix is user's existing change;
  this ZIP does not overwrite it. Uvicorn and new test entrypoints use
  explicit Python 3.12 SelectorEventLoop. Starlette emitted a deprecation
  warning about httpx TestClient compatibility, but current pinned tests
  passed; review migration to its supported future client separately.

Do not count this synthetic engineering evidence as real legal quality or
production certification. Record actual Windows commands in the five daily
progress logs.
