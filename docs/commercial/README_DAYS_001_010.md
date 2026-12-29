# Commercial expansion — Days 001–010

This is an **additive overlay** for your existing Citation-Aware-Legal-Research-Engine.
The known upstream baseline is GitHub commit `c912c018a48240793729289fffa9c41393ef3e05`.
Do not replace your original repo. The ZIP contains relative paths from the repo root,
not another nested project. No existing tracked source file is replaced at that baseline.
The new modules use the existing Python namespace and manifest format.

## Files added

- `src/ingestion/commercial_intake.py` — baseline inventory, source review/manifest validation, local PDF hash archive, SQLite checkpointing, duplicate/revision review, run reports.
- `src/ingestion/commercial_bridge.py` — validated manifest bridge to existing `src/processing/process_corpus.py`, using isolated output folders.
- `src/ingestion/commercial_benchmark.py` — temporary synthetic corpus generation and two-pass benchmark.
- `data/raw/commercial_source_policy.csv` — pending-by-default policy template (not a license or permission).
- `tests/test_commercial_intake.py` — offline regression tests; includes actual processor integration test.
- `docs/commercial/` — this runbook, verification evidence and daily checklist.

The new module **does not call the internet**, access browser sessions, or fetch from a blocked source.
Existing downloader behavior is not modified in this batch; Day 012 will address its warn-and-continue behavior.

## Windows installation (CMD)

1. Run `git status` from `D:\legal-research-engine`, save/review your own changes first.
2. Download the ZIP and extract its contents directly to the existing root (where `src`, `data`, `tests`, `reports` already exist).
   Example (adjust download path):
   ```bat
   cd /d D:\legal-research-engine
   powershell -NoProfile -Command "Expand-Archive -LiteralPath (Join-Path $env:USERPROFILE 'Downloads\Legal_Research_Engine_Days_001_010.zip') -DestinationPath 'D:\legal-research-engine'"
   ```
   Do not use `-Force` if any new filename already exists locally. Compare files before replacing.
   If the ZIP is in another location, use its absolute path.
3. Activate your existing virtual environment.
   ```bat
   .venv\Scripts\activate
   python --version
   python -c "import fitz; print(fitz.VersionBind)"
   ```
   PyMuPDF is already part of your project's requirements. If it is missing, install it using `python -m pip install pymupdf` in the virtual environment.
   Python 3.10+ required; verified here with Python 3.12 and PyMuPDF 1.26.6.
   The new tests use standard-library unittest, not pytest.

## Run in order

### 1. Baseline and schema verification

```bat
python -m py_compile src\ingestion\commercial_intake.py src\ingestion\commercial_bridge.py src\ingestion\commercial_benchmark.py
python -m src.ingestion.commercial_intake baseline
python -m src.ingestion.commercial_intake validate
```

Reports: `data\processed\commercial\baseline.json` and `validation.json`.

The default source register deliberately has every source PENDING. With your old
56-row manifest, the expected outcome is 56 valid metadata rows and 56 blocked
by policy (unless you have changed the manifest since the audited baseline). Exit code 2
is intentional when there are blocked or rejected rows. It is not a crash.

### 2. Review source permissions before ingesting any actual PDFs

Inspect `data\raw\commercial_source_policy.csv`. For a verified source,
record actual review evidence, valid ISO review date, source hosts, permitted
scope(s) separated by semicolons, and any expiry date. Use APPROVED only after
the appropriate authorization is verified. Otherwise keep PENDING or DENIED.
An approved research scope does **not** permit commercial operation, redistribution,
or automated access. A local-only source with no URL may use blank hosts; any
source URL must be HTTPS and match an explicitly listed exact hostname. Do not
invent approval evidence or change a blocked source to APPROVED just to pass a test.
Keep any confidential review evidence in a restricted location; the policy
contains a reference to it, not private agreement text. The template contains
no approval, and no actual legal determination is made by these scripts.

### 3. Controlled local intake

```bat
python -m src.ingestion.commercial_intake run --scope research
```

Default input remains `data/raw/manifest_deduped.csv`; input is read only.
The run prints its ID, counts and scope. Run IDs track bound inputs and checkpoint state; resume refreshes reports.
Repeat with a **new** run to check for updated files. Resume a failed/missing
file with the same manifest/policy and limits:

```bat
python -m src.ingestion.commercial_intake run --scope research --resume RUN_ID
```

Replace RUN_ID with the printed value. A changed manifest or policy requires a
new run. Resume retries FAILED and pending jobs; previously terminal blocked/review
records remain terminal for that run. Default limits: 100 MiB and 3,000 pages per PDF.
Optional `--max-mib` and `--max-pages` must be unchanged for resume.
If a manifest supplies a SHA-256, bytes must match. Original historical Windows
paths may relocate by identical filename into `data/raw/sample_cases/`; this
is local path compatibility, not source verification. A source authority review
and a reviewed revision workflow are still needed. Duplicate/revision candidates
are archived but excluded from export; nothing is automatically merged or
promoted, and current bytes are not overwritten.

The ledger stores local state under `data/processed/commercial/intake.sqlite3`.
Objects are kept under `objects/<sha-prefix>/<sha>.pdf`. In each
`runs/<RUN_ID>/` you get:
- `summary.json`: counts and manifest hash
- `intake_results.csv`: READY, UNCHANGED, REVIEW, BLOCKED, FAILED and reason
- `manifest_rejections.csv`: invalid metadata rows
- `version_registry.csv`: current / duplicate / revision candidate records
- `coverage.csv`: source, court and **metadata year** (not decision year)
- `manifest_ready.csv`: only eligible verified local assets, compatible with existing processor fields

Exit code 0 = all accepted manifest rows ready/unchanged, nonempty, no rejects;
2 = partial/blocked/empty or invalid rows; 1 = CLI/runtime error. A successful
hash/parse check is not legal identity, document text accuracy or rights certification.

### 4. Existing corpus processor bridge

Run only when the intake report shows ready records. Copy the actual RUN_ID:

```bat
python -m src.ingestion.commercial_bridge --run-id RUN_ID --verify-only
python -m src.ingestion.commercial_bridge --run-id RUN_ID
```

The bridge first rechecks the exported manifest hash, current versions,
source policy scope, asset paths and SHA-256. It runs your **existing**
`process_corpus.py` with temporary path overrides in a fresh process-specific
processing directory. The original `data/processed/documents`, `text`,
`corpus_processing_manifest.csv` and `reports` are not overwritten.
Results: `data/processed/commercial/runs/RUN_ID/processing/EXTRACTION_ID/`.
For a live repo that changed the legacy processor contract, the bridge must be
reviewed before use. OCR/text quality still requires further processing and review.
This is a single-machine offline intake, not yet a multi-worker production system.

### 5. Synthetic benchmark and test suite (can run even when all real sources are pending)

```bat
python -m src.ingestion.commercial_benchmark --count 1000
python -m unittest discover -s tests -p "test_commercial_*.py" -v
```

Expected: 1,000 generated synthetic PDFs accepted first pass; 1,000 unchanged
on second pass. They are tiny generated fixtures, **not actual judgments**.
They are processed inside a disposable temporary directory. Timing varies by
hardware; the report at `data/processed/commercial/synthetic_benchmark.json`
is not a real-world production SLO. No raw actual PDFs are included in this ZIP.
The separate test suite exercises local PDF integrity, approval scopes, dates,
paths, hash and ID conflicts, duplicate/revision review, resume, export
tampering, the bridge and synthetic benchmark.

## Commit after your own verification

```bat
git status
git add src/ingestion/commercial_intake.py src/ingestion/commercial_bridge.py src/ingestion/commercial_benchmark.py tests/test_commercial_intake.py data/raw/commercial_source_policy.csv docs/commercial/README_DAYS_001_010.md docs/commercial/DAYS_001_010_CHECKLIST.md docs/commercial/DAYS_001_010_VERIFICATION.md
git diff --cached --stat
git commit -m "feat(ingestion): add commercial corpus intake foundation days 001-010"
git push
```

Do not commit raw PDFs, corpus SQLite, generated state, private approval details,
or secret keys. Existing project .gitignore already excludes data/processed/.

## Remaining work

Real-source approvals and actual corpus tests remain pending, as do source
fetching, source-specific compliance, reviewer UI for duplicates/revisions,
PDF sandboxing, concurrent worker design, database migration and scaling.
The benchmark does not establish production accuracy, throughput, legal validity,
or commercial permission. Days 011 onward continue those workstreams.
