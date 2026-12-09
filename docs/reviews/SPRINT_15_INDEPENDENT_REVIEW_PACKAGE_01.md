# Sprint 15 CSV Extraction — Independent Review Package

**Status: review preparation only. Sprint 15 is not independently approved.**

This package records the current checkout and provides source/test appendices for independent review. No production code, tests, database configuration, or Docker configuration was changed to prepare this package. The prior Sprint 13/14 untracked plans and review artifacts were preserved.

## Contents

1. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_01.md` — index, Git snapshot, inventory, verification ledger, review findings, and limitations.
2. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_02.md` — CSV parser, storage read, admission, models, schemas, API, authorization, and data flow.
3. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_03.md` — shared-worker dispatch, failure classification, lease fencing, atomic persistence, migration, and activity aggregation.
4. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_04.md` — CSV upload, API client, status/results UI, activity navigation, and frontend tests.
5. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_05.md` — complete CSV parser/storage/paging unit tests and backend API/activity integration tests.

Source links in the appendices point to complete current files in the repository; verbatim diffs are included for the modified tracked implementation files where a review should distinguish the Sprint 15 addition from the pre-existing Sprint 14 baseline.

## Git snapshot at review start

- Branch: `main`.
- HEAD: `53821931f430181155aca5a4a0dd3abd121b0517`.
- Upstream: `origin/main` (`git rev-parse --abbrev-ref --symbolic-full-name '@{u}'`).
- Tracking state: branch ref matches upstream; no ahead/behind marker.
- Staged: none (`git diff --cached --stat` produced no output).
- Unstaged tracked files: 17.
- Untracked files: 32.
- No commit, push, reset, clean, staging, or Git-history modification was performed. No database or Docker configuration was changed, and no live migration was run.

`git status --short --branch` at review start:

```text
## main...origin/main
 M alembic/env.py
 M apps/web/src/api/extractions.ts
 M apps/web/src/api/files.ts
 M apps/web/src/api/generated/schema.d.ts
 M apps/web/src/app/routes.tsx
 M apps/web/src/features/files/extraction-results-page.tsx
 M apps/web/src/features/files/project-files-page.tsx
 M apps/web/src/features/processing/processing-status-page.test.tsx
 M apps/web/src/features/processing/processing-status-page.tsx
 M backend/app/core/config.py
 M backend/app/main.py
 M backend/app/models/__init__.py
 M backend/app/models/enums.py
 M backend/app/models/file_asset.py
 M backend/app/services/processing_operation_completion.py
 M backend/app/services/processing_operation_executor.py
 M tests/unit/test_processing_operation_executor.py
?? .junie/plans/processing-worker-concurrency-tests.md
?? .junie/plans/sprint-13-frontend-foundation.md
?? .junie/plans/sprint-14-file-activity.md
?? .junie/plans/worker-failure-integration-coverage.md
?? .junie/plans/xlsx-worksheet-to-csv.md
?? alembic/versions/e2a41d8c6b7f_add_csv_extraction.py
?? apps/web/src/features/files/csv-extraction-results.test.tsx
?? apps/web/src/features/files/csv-extraction-results.tsx
?? apps/web/src/features/files/file-activity-page.test.tsx
?? apps/web/src/features/files/file-activity-page.tsx
?? apps/web/src/features/files/project-files-page.test.tsx
?? backend/app/api/csv_extraction.py
?? backend/app/api/file_activity.py
?? backend/app/models/csv_extraction.py
?? backend/app/schemas/csv_extraction.py
?? backend/app/schemas/file_activity.py
?? backend/app/services/csv_asset_extraction.py
?? backend/app/services/csv_extraction.py
?? backend/app/services/csv_extraction_admission.py
?? backend/app/services/file_activity.py
?? docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md
?? docs/reviews/SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md
?? tests/integration/test_csv_extraction_api_integration.py
?? tests/integration/test_file_activity_api_integration.py
?? tests/unit/services/test_csv_asset_extraction.py
?? tests/unit/services/test_csv_extraction_paging.py
?? tests/unit/services/test_csv_extraction_parser.py
```

### Inventory and the “32 changed files” discrepancy

The exact tracked diff inventory is the 17 `M` paths above. `git diff --stat` reports **17 files changed, 667 insertions(+), 39 deletions(-)**; its statistics do not include untracked files. There are exactly 32 untracked paths in the snapshot, not 32 tracked modifications. Of these, 13 are Sprint 15 CSV feature additions (the CSV migration, parser/storage/admission/API/schema/model, CSV UI and tests); seven are earlier Sprint 14 activity implementation/test files; the remaining 12 are five existing Junie plans, two Sprint 13 review artifacts, and five Sprint 14 review-package files. The activity backend/test files are pre-existing untracked Sprint 14 artifacts now showing CSV integration in their current contents; Git cannot represent a separate baseline diff for untracked files.

Thus `## main...origin/main` only reports branch/upstream divergence. It does **not** say the worktree is clean. The apparent “32 changed files” figure corresponds to the current untracked-path count, not the complete worktree inventory. At review start there were 49 status entries total (17 modified tracked + 32 untracked), and no staged changes.

### Complete tracked changed-file inventory

```text
alembic/env.py
apps/web/src/api/extractions.ts
apps/web/src/api/files.ts
apps/web/src/api/generated/schema.d.ts
apps/web/src/app/routes.tsx
apps/web/src/features/files/extraction-results-page.tsx
apps/web/src/features/files/project-files-page.tsx
apps/web/src/features/processing/processing-status-page.test.tsx
apps/web/src/features/processing/processing-status-page.tsx
backend/app/core/config.py
backend/app/main.py
backend/app/models/__init__.py
backend/app/models/enums.py
backend/app/models/file_asset.py
backend/app/services/processing_operation_completion.py
backend/app/services/processing_operation_executor.py
tests/unit/test_processing_operation_executor.py
```

### Complete untracked-file inventory at review start

```text
.junie/plans/processing-worker-concurrency-tests.md
.junie/plans/sprint-13-frontend-foundation.md
.junie/plans/sprint-14-file-activity.md
.junie/plans/worker-failure-integration-coverage.md
.junie/plans/xlsx-worksheet-to-csv.md
alembic/versions/e2a41d8c6b7f_add_csv_extraction.py
apps/web/src/features/files/csv-extraction-results.test.tsx
apps/web/src/features/files/csv-extraction-results.tsx
apps/web/src/features/files/file-activity-page.test.tsx
apps/web/src/features/files/file-activity-page.tsx
apps/web/src/features/files/project-files-page.test.tsx
backend/app/api/csv_extraction.py
backend/app/api/file_activity.py
backend/app/models/csv_extraction.py
backend/app/schemas/csv_extraction.py
backend/app/schemas/file_activity.py
backend/app/services/csv_asset_extraction.py
backend/app/services/csv_extraction.py
backend/app/services/csv_extraction_admission.py
backend/app/services/file_activity.py
docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md
docs/reviews/SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md
docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md
docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md
docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md
docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md
docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md
tests/integration/test_csv_extraction_api_integration.py
tests/integration/test_file_activity_api_integration.py
tests/unit/services/test_csv_asset_extraction.py
tests/unit/services/test_csv_extraction_paging.py
tests/unit/services/test_csv_extraction_parser.py
```

The original untracked Junie plans and review documents remain unchanged. The five paths introduced by this package will be additional untracked files in the final status.

## Verification ledger

These are actual recorded results, not inferred from collection. No tests were rerun as part of package preparation.

| Area | Exact command | Recorded result |
|---|---|---|
| Parser, storage, paging, executor unit tests | `uv run pytest tests/unit/services/test_csv_extraction_parser.py tests/unit/services/test_csv_asset_extraction.py tests/unit/services/test_csv_extraction_paging.py tests/unit/test_processing_operation_executor.py -q` | **52 passed** in 1.89s. |
| CSV API + file-activity integration | `uv run pytest tests/integration/test_csv_extraction_api_integration.py tests/integration/test_file_activity_api_integration.py -q` | Failed during shared fixture setup: recorded summary says **6 setup errors**; no assertions ran. The connection failure is documented below. |
| Integration test collection | `uv run pytest --collect-only -q tests/integration/test_csv_extraction_api_integration.py tests/integration/test_file_activity_api_integration.py` | **8 collected**, none executed. Collection is not a pass. The separate execution report says six setup errors, so the captured run summaries are inconsistent about the number of selected/erroring cases. |
| Complete backend suite | `uv run pytest -q` | **550 passed, 16 skipped, 31 failed, 159 errors** in 893.33s. Most integration errors were connection/setup failures; multiple unrelated integration failures and the readiness 503 are in the recorded run. This is not a passing suite. |
| Ruff | `uv run ruff check backend/app/core/config.py backend/app/models/enums.py backend/app/models/file_asset.py backend/app/models/__init__.py backend/app/models/csv_extraction.py backend/app/services/csv_extraction.py backend/app/services/csv_asset_extraction.py backend/app/services/csv_extraction_admission.py backend/app/services/processing_operation_completion.py backend/app/services/processing_operation_executor.py backend/app/api/csv_extraction.py backend/app/schemas/csv_extraction.py backend/app/main.py alembic/env.py alembic/versions/e2a41d8c6b7f_add_csv_extraction.py tests/unit/services/test_csv_extraction_parser.py tests/unit/services/test_csv_asset_extraction.py tests/unit/services/test_csv_extraction_paging.py tests/unit/test_processing_operation_executor.py tests/integration/test_csv_extraction_api_integration.py tests/integration/test_file_activity_api_integration.py` | Passed (all listed Python files). |
| Ruff format | `uv run ruff format --check backend/app/core/config.py backend/app/models/enums.py backend/app/models/file_asset.py backend/app/models/__init__.py backend/app/models/csv_extraction.py backend/app/services/csv_extraction.py backend/app/services/csv_asset_extraction.py backend/app/services/csv_extraction_admission.py backend/app/services/processing_operation_completion.py backend/app/services/processing_operation_executor.py backend/app/api/csv_extraction.py backend/app/schemas/csv_extraction.py backend/app/main.py alembic/env.py alembic/versions/e2a41d8c6b7f_add_csv_extraction.py tests/unit/services/test_csv_extraction_parser.py tests/unit/services/test_csv_asset_extraction.py tests/unit/services/test_csv_extraction_paging.py tests/unit/test_processing_operation_executor.py tests/integration/test_csv_extraction_api_integration.py tests/integration/test_file_activity_api_integration.py` | Passed; all 21 files already formatted. |
| Backend type check | `uv run mypy backend` | Passed; no issues in 105 source files. |
| Frontend tests | `npm --prefix 'apps/web' run 'test'` | **54 passed**, 0 failed across 11 test files. |
| TypeScript | `npx --prefix 'apps/web' 'tsc' '--noEmit' '-p' 'apps/web/tsconfig.app.json'` | Passed, exit code 0; no output. |
| Production build | `npm --prefix 'apps/web' run 'build'` | Passed; TypeScript passed, Vite transformed 109 modules, build completed in 1.80s. |
| Whitespace diff check | `git diff --check` | Passed, no output. This checks tracked diffs, not untracked Markdown files. |
| Migration offline upgrade SQL | `uv run alembic upgrade head --sql` | Passed; generated PostgreSQL SQL through revision `e2a41d8c6b7f`. |
| Migration offline downgrade SQL (initial attempt) | `uv run alembic downgrade -1 --sql` | Failed: offline downgrade requires a `<fromrev>:<torev>` revision range. |
| Migration offline downgrade SQL (range) | `uv run alembic downgrade e2a41d8c6b7f:4d91c73a8ef2 --sql` | Passed; generated SQL dropping CSV tables, deleting CSV operation rows, restoring the operation-type check, and setting the version to `4d91c73a8ef2`. No live database upgrade/downgrade was run. |

### PostgreSQL connection failure

The sanitized terminal exception is exactly:

```text
ConnectionRefusedError: [WinError 1225] The remote computer refused the network connection
```

The failure originates while `tests/integration/conftest.py::db_session` enters `test_engine.connect()`, before the tests can create fixtures or reach assertions. PostgreSQL was unavailable/refusing the connection; no database URL, credential, or Docker setting was changed. Do not treat the integration tests, the collected count, or offline migration SQL generation as live database validation.

## Security/reliability review summary

The full source and relevant diffs are in packages 02–05. The following are code-inspection findings, not claims that database-backed behavior was exercised:

- `parse_csv` uses Python's strict CSV reader, comma delimiter, UTF-8 with optional BOM (`utf-8-sig`), and retains values as strings. Embedded quoted newlines, CRLF/LF, Unicode, blank records, ragged records, and malformed/invalid-encoding cases have unit coverage.
- Input bytes, records, maximum columns, aggregate cells, per-cell UTF-8 bytes, serialized output bytes, and parser deadline have settings. Parsing materializes the bounded result in memory before persistence; configured serialized-output limits do not measure Python object overhead. The parser checks its deadline at record boundaries, so an individual parse of a large record can run past the nominal deadline until the row is returned.
- The upload filename/MIME is only a UI hint; extraction reads actual stored bytes via the storage abstraction into a temporary copy. Source immutability is covered by a storage unit test and an integration test that could not execute in this environment.
- Cell values, including formula-like strings, are persisted as strings and rendered through React text nodes. No formula interpreter is present. Formula-like values could still require spreadsheet-injection mitigation if a future export feature serializes them into a spreadsheet; that is not this preview's behavior.
- `POST` uses file-writer membership authorization; `GET` uses file-reader membership authorization. Those backend dependencies, not client-side route visibility, enforce access. Missing/inaccessible resources are concealed as 404 by the authorization dependency. Integration assertions for role behavior could not run against PostgreSQL here.
- Admission serializes on the file row, checks for an existing CSV operation, and returns a conflict on duplicates; it is not replay-idempotent for a duplicate POST. The existing durable operation/worker lifecycle is reused.
- Completion validates operation ID, asset ID, type, status, lease generation, lease owner, and unexpired database-clock lease in the same transaction that inserts metadata and rows. This prevents stale workers from publishing partial output, by code design; DB integration tests are blocked.
- Result paging is ascending and exclusive on `sequence_number`, bounded to 500, fetches `limit + 1`, and emits the last returned sequence only if more rows exist. The response is withheld until operation status is completed; empty completed extractions return metadata and an empty page.
- Generic storage/worker exceptions map to stable safe codes; raw exceptions and file contents are not intentionally returned. The existing failure service validates bounded diagnostics and has lease fences.
- Activity retrieval reuses the Sprint 14 `UNION ALL` feed; CSV extraction appears in the generic processing-operation branch, with no new activity store. Integration activity coverage includes a CSV operation, but could not execute against PostgreSQL.

## Known limitations and review gates

- Independent approval is pending. In particular, PostgreSQL-backed API authorization, persistence atomicity, paging, activity aggregation, uniqueness/FK/cascade, and live migration upgrade/downgrade have not been verified in this environment.
- The full backend run is red with 31 failures and 159 errors; although the dominant issue is database connection refusal, the 31 failures must be triaged in a functioning test environment before the implementation can be approved.
- The offline downgrade is destructive to CSV operation/results data by design (`DELETE FROM processing_operations WHERE operation_type = 'csv_extraction'`); it was only SQL-generated, never executed.
- The temporary-copy size check after `storage.copy_to` prevents parsing an oversized copied object but does not itself impose a storage-level cap during copy. Normal asset metadata is checked before copying; backing-object size mismatch behavior merits review.
- Parser timeout is cooperative at row boundaries, and in-memory usage includes Python object overhead beyond the configured serialized JSON byte ceiling.
- CSV dialect support is intentionally comma-only UTF-8/UTF-8-BOM; no delimiter sniffing, TSV, legacy encoding, header inference, type coercion, formula execution, retry button, or CSV export is added.

## Preparation boundary

Only the five numbered review Markdown files named above are created by this task. The pre-existing plans, Sprint 13 artifacts, Sprint 14 review documents, implementation, and test files are preserved. No Git operation changed history, and no Sprint 15 independent approval is implied.

## Final Git status after package creation

`git status --short --branch --untracked-files=all`:

```text
## main...origin/main
 M alembic/env.py
 M apps/web/src/api/extractions.ts
 M apps/web/src/api/files.ts
 M apps/web/src/api/generated/schema.d.ts
 M apps/web/src/app/routes.tsx
 M apps/web/src/features/files/extraction-results-page.tsx
 M apps/web/src/features/files/project-files-page.tsx
 M apps/web/src/features/processing/processing-status-page.test.tsx
 M apps/web/src/features/processing/processing-status-page.tsx
 M backend/app/core/config.py
 M backend/app/main.py
 M backend/app/models/__init__.py
 M backend/app/models/enums.py
 M backend/app/models/file_asset.py
 M backend/app/services/processing_operation_completion.py
 M backend/app/services/processing_operation_executor.py
 M tests/unit/test_processing_operation_executor.py
?? .junie/plans/processing-worker-concurrency-tests.md
?? .junie/plans/sprint-13-frontend-foundation.md
?? .junie/plans/sprint-14-file-activity.md
?? .junie/plans/worker-failure-integration-coverage.md
?? .junie/plans/xlsx-worksheet-to-csv.md
?? alembic/versions/e2a41d8c6b7f_add_csv_extraction.py
?? apps/web/src/features/files/csv-extraction-results.test.tsx
?? apps/web/src/features/files/csv-extraction-results.tsx
?? apps/web/src/features/files/file-activity-page.test.tsx
?? apps/web/src/features/files/file-activity-page.tsx
?? apps/web/src/features/files/project-files-page.test.tsx
?? backend/app/api/csv_extraction.py
?? backend/app/api/file_activity.py
?? backend/app/models/csv_extraction.py
?? backend/app/schemas/csv_extraction.py
?? backend/app/schemas/file_activity.py
?? backend/app/services/csv_asset_extraction.py
?? backend/app/services/csv_extraction.py
?? backend/app/services/csv_extraction_admission.py
?? backend/app/services/file_activity.py
?? docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md
?? docs/reviews/SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md
?? docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_01.md
?? docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_02.md
?? docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_03.md
?? docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_04.md
?? docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_05.md
?? tests/integration/test_csv_extraction_api_integration.py
?? tests/integration/test_file_activity_api_integration.py
?? tests/unit/services/test_csv_asset_extraction.py
?? tests/unit/services/test_csv_extraction_paging.py
?? tests/unit/services/test_csv_extraction_parser.py
```

Final state remains `main` tracking `origin/main`, HEAD `53821931f430181155aca5a4a0dd3abd121b0517`, with 17 unstaged tracked modifications, 37 untracked files, and no staged changes. The five `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_*.md` documents are the only paths created by this review-preparation task.