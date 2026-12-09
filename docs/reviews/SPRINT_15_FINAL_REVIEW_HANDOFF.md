# ForgeStruct Sprint 15 — CSV Extraction Final Review Handoff

**Purpose:** self-contained independent-review handoff for the CSV extraction vertical slice. Sprint 15 review approval remains a separate decision; this document does not approve the implementation. It records source behavior, test evidence, the PostgreSQL remediation results, and what remains unverified during documentation preparation.

## Evidence status and how to read earlier review packages

The five numbered Sprint 15 independent-review packages were prepared before PostgreSQL was restored and include the earlier connection-refused blocker, failed full suite, and offline-only migration boundary. Those results are historically accurate for that earlier attempt but are superseded for the requested database verification by the later remediation record below: a separate disposable PostgreSQL database was used, 38 focused integrations and the full backend suite passed, and the CSV migration was upgraded, downgraded, and reapplied there. The older review artifacts are preserved unchanged; this handoff is the consolidated post-remediation record.

Verification results below are recorded from the remediation run. **No test, migration, or database write was rerun while preparing this handoff.** The current implementation is described from source and the captured review material; this task did not make application-code or test changes.

## End-to-end data flow

1. A writer uploads/registers a file through the existing project-file workflow. `.csv` in the browser picker enables the action but is not trusted by the server.
2. `POST /files/{file_asset_id}/csv-extraction` is guarded by `require_file_asset_writer`. Admission locks the file row, checks availability and an existing CSV operation, then persists one pending `ProcessingOperation`. Duplicate admission returns `409 Conflict`.
3. The shared `ProcessingOperationWorker` claims the durable operation. The existing executor dispatches `csv_extraction` to the CSV asset service; there is no separate CSV queue or worker.
4. The asset service checks the asset and configured size, copies the original into a private temporary directory through the configured storage abstraction, checks the copied byte size, and parses the temporary copy. It does not mutate the source object.
5. The parser returns bounded ordered string records. Shared completion checks the worker lease fence and writes operation completion, extraction metadata, and ordered row batches within one database transaction.
6. `GET /files/{file_asset_id}/csv-extraction` requires file-reader access and returns metadata with an ascending exclusive sequence page only after successful operation completion. The generic operation-status endpoint reports pending, retry, or failure state before results are ready.
7. The existing file activity feed shows `csv_extraction` as one generic processing operation. The UI provides status polling and, after success, a link to the paginated row view.

Principal source: `backend/app/services/csv_extraction.py`, `csv_asset_extraction.py`, `csv_extraction_admission.py`, `backend/app/services/processing_operation_executor.py`, `processing_operation_completion.py`, `backend/app/api/csv_extraction.py`, and frontend files listed under [review materials](#review-materials).

## CSV dialect, parsing, and resource limits

The parser uses Python's strict CSV reader with `delimiter=","`, `strict=True`, `encoding="utf-8-sig"`, and `newline=""`. It accepts UTF-8 with an optional UTF-8 BOM, standard comma-separated quoting, quoted embedded newlines, CRLF/LF, Unicode, blank records, and ragged row lengths. It does not infer a header, sniff delimiters, coerce types, evaluate formulas, or accept legacy encodings/TSV as a promised feature. Parsed values remain strings. A null character is rejected as malformed.

Invalid UTF-8 maps to `CSV_UNSUPPORTED_ENCODING`; CSV syntax errors map to `CSV_MALFORMED`. Configured limit failures carry stable codes, rather than raw parser exceptions. Worker failure handling exposes bounded safe codes/messages, not raw storage errors or source contents.

Default independently configurable safety ceilings from `backend/app/core/config.py`:

| Setting | Default | Enforcement intent |
|---|---:|---|
| `processing_csv_max_input_bytes` | 104,857,600 bytes (100 MiB) | Asset metadata and copied file size before parsing; parser checks input path size too. |
| `processing_csv_max_rows` | 100,000 | Parsed records. |
| `processing_csv_max_columns` | 10,000 | Fields in one record. |
| `processing_csv_max_cells` | 1,000,000 | Aggregate parsed cells. |
| `processing_csv_max_cell_bytes` | 1,048,576 bytes (1 MiB) | UTF-8 bytes per cell. |
| `processing_csv_max_output_bytes` | 20,971,520 bytes (20 MiB) | Serialized JSON row representation. |
| `processing_csv_timeout_seconds` | 120 seconds | Cooperative monotonic deadline checked at row boundaries and after parsing. |

The parser temporarily adjusts the process-wide CSV field-size limit under a lock and restores it in `finally`. It materializes the bounded parsed rows in memory before persistence. The serialized output limit is not a direct measurement of Python object overhead, and the deadline is cooperative at row boundaries: one unusually large parser record can overrun the nominal deadline until it is returned. The storage copy is checked after `copy_to`; this does not impose a storage-level cap during copying, although asset metadata is checked beforehand. These are reviewable resource-risk boundaries, not claims of a hard real-time or exact-heap bound.

CSV has no reliable magic signature. Extension/MIME are UI hints only; bytes are validated during extraction. Formula-like values are retained and displayed as inert text nodes. No formula interpreter is present. If a future feature exports these strings to a spreadsheet, it needs separate formula-injection mitigation.

## Durable admission, worker execution, and failure semantics

Admission rejects an already-active/existing CSV extraction for the file with a conflict; it is one durable operation per file/operation type, not a replay-idempotent POST contract. The file-row lock serializes the availability/existing-operation checks, and the database uniqueness constraints provide persistence safeguards.

The generic worker claims eligible pending, due `retry_wait`, or expired processing rows using existing lease logic (`FOR UPDATE SKIP LOCKED`), increments attempt/lease generation, and records owner/expiry. Executor dispatch explicitly handles `ProcessingOperationType.CSV_EXTRACTION`; it keeps the shared lease-renewal behavior and invokes shared completion. No dedicated scheduler, queue, worker, or runtime dependency is introduced.

CSV malformed/unsupported/limit errors are permanent failures with safe codes. Unexpected storage/worker exceptions map to retryable `CSV_EXTRACTION_FAILED`; consistency/integrity errors use the shared integrity disposition (`needs_attention`). The shared failure service writes bounded diagnostics and fences the state transition; it does not expose raw exception text to the API.

## Lease fencing and atomic persistence

Before publishing results, shared completion updates the operation only when operation ID, file ID, operation type, `processing` state, lease generation, lease owner, and an unexpired database-clock lease match the claim. A stale claim raises a lease-lost failure and cannot publish output. The same `session.begin()` transaction validates the file/result uniqueness, sets the operation to completed, inserts one `CsvExtraction` metadata row, and writes all `CsvExtractionRow` batches (250 rows per batch; sequence starts at 1). Any failure rolls back the status and result writes together. API retrieval checks completed status and does not expose partial rows.

This is the implementation design and is covered by the successful database-backed worker/completion integration run recorded below. It is not a claim that arbitrary external storage copying is part of the PostgreSQL transaction; source bytes are read through the storage abstraction before completion.

## Schema and migration

Migration: `alembic/versions/e2a41d8c6b7f_add_csv_extraction.py`.

- Revision `e2a41d8c6b7f`; parent `4d91c73a8ef2`.
- Replaces the `processing_operations` type `CHECK` to allow `csv_extraction` in addition to PDF/DOCX/XLSX extraction and XLSX-to-CSV transformation.
- `csv_extractions`: UUID primary key; non-null file and processing-operation foreign keys with `ON DELETE CASCADE`; encoding, one-character delimiter, row and column counts; nonnegative count/nonempty encoding/single-character delimiter checks; unique file and unique operation constraints.
- `csv_extraction_rows`: UUID primary key; extraction FK with `ON DELETE CASCADE`; positive sequence constraint; JSON cell array; unique `(extraction_id, sequence_number)` constraint.
- The primary keys and unique constraints provide five primary/unique indexes in total; the `(extraction_id, sequence_number)` unique index also supports the file's ordered page query. No separate activity index/table is added.
- No separate activity table. The processing operation is the activity record.

Downgrade drops CSV row/metadata tables, deletes processing operations with type `csv_extraction`, then restores the prior processing-operation check. That deletion is destructive to CSV operation/result data and was run only on the explicitly disposable verification database—not the development DB.

### Recorded live migration verification and database isolation

Historical, post-remediation commands were run with a process-scoped connection override targeting the disposable database; `.env`, credentials, and the development database target were not changed:

```text
uv run alembic current                 -> e2a41d8c6b7f (head)
uv run alembic downgrade -1            -> prior revision 4d91c73a8ef2
uv run alembic upgrade head             -> reapplied e2a41d8c6b7f
```

Catalog inspection after re-upgrade confirmed the CSV tables, constraints, cascading foreign keys, uniqueness, indexes, and `csv_extraction` processing-operation check. The disposable database was `forgestruct_sprint15_verify_20261209`; a later read-only query recorded its current revision as `e2a41d8c6b7f`. The existing development database `forgestruct` was separately queried and remained at `4d91c73a8ef2`. The old review package's statement that migration verification was offline-only applies to the earlier pre-remediation snapshot; live disposable-database verification is the later result.

Database names and revisions are provided without credentials or connection URLs. The later queries confirmed the disposable database remained present and the development database remained at its pre-migration revision. These checks are recorded history, not rerun during documentation preparation.

## API contracts and authorization

### Admission

```http
POST /files/{file_asset_id}/csv-extraction
```

Requires file-writer membership. Success is `202 Accepted` with the existing durable operation fields: `id`, `file_asset_id`, `operation_type: "csv_extraction"`, `status`, `attempt_count`, `last_error_code`, `created_at`, `updated_at`. Missing/inaccessible files are safely concealed through the existing file authorization path; unavailable assets and duplicate operations produce a generic `409` conflict. A viewer cannot start work.

### Results

```http
GET /files/{file_asset_id}/csv-extraction?limit=100&after_sequence=0
```

Requires file-reader membership. `limit` is bounded `1..500`; `after_sequence` is bounded `0..2_147_483_647`, default `0`. The response contains extraction `id`, `file_asset_id`, `encoding`, `delimiter`, `row_count`, `column_count`, `items: [{sequence_number, cells: string[]}]`, `limit`, and `next_after_sequence: integer | null`.

Rows are ordered ascending by sequence number, and the cursor is exclusive. The service fetches `limit + 1` to detect another page and returns the last included sequence only when more data exists. A completed empty extraction returns metadata and no rows/cursor. Missing operation is `404`; an operation that is not successfully complete is `409`, with no partial result rows. Outsider and missing asset are safely concealed by the membership-derived reader guard. Frontend route state is not the authorization boundary.

## Frontend upload, status, activity, and result view

The project-file picker adds `.csv`; `getExtractionKind` maps the extension to the action but does not validate file contents. A writer-authorized UI action calls the typed start method and navigates to the generic operation status route. The existing processing page polls active states, including `retry_wait`; after `completed`, it offers **View extracted rows**. Terminal errors use the safe code. The extraction results dispatcher selects `CsvExtractionResults`, which calls the paginated API, provides loading/error/empty states, and renders a named focusable scroll region with semantic table caption/headers and Previous/Next controls. Cell values are interpolated as ordinary React text, not HTML or executable code.

Sprint 14 activity integration is additive: CSV uses the generic `processing_operation` branch with `operation_type=csv_extraction` and the durable operation ID; no activity store or query branch is added. Existing PDF/DOCX/XLSX and XLSX-to-CSV routes remain in the shared UI.

## Two post-review remediation fixes

The API response path constructs row schemas from SQLAlchemy objects: `GET /files/{file_asset_id}/csv-extraction` → `get_csv_extraction_page` → `CsvExtractionRowResponse.model_validate(row)`. Pydantic's default model configuration expects mapping-style input; ORM row objects expose fields as attributes. The fix adds attribute validation to the row response schema:

```python
class CsvExtractionRowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence_number: int
    cells: list[str]
```

The recorded reproduction without this setting failed validation for the returned SQLAlchemy row. `test_csv_extraction_api_authorization_and_result_pagination` exercises the completed result response and paged row serialization; it passed in the post-remediation database-backed run.

The API integration test's `override_auth_db_session` fixture was adjusted to release its auth-session savepoint even on dependency teardown:

```python
async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        try:
            yield session
        finally:
            if session.in_transaction():
                await session.commit()
```

The fixture's session is bound to the test connection with `join_transaction_mode="create_savepoint"`; the integration fixture owns an outer transaction that it rolls back. The `finally` commit releases the auth session's active transaction/savepoint while leaving the test's externally owned outer transaction to fixture teardown. It does not alter production authentication, skip token/user checks, suppress commit exceptions, or conceal transaction failures; a commit exception propagates and fails the test.

These were the only files changed in the database-verification remediation: `backend/app/schemas/csv_extraction.py` and `tests/integration/test_csv_extraction_api_integration.py` (both are untracked files in this shared worktree, so ordinary `git diff` has no baseline hunk for them).

## Tests and verification — actual recorded results

Results below were recorded after the PostgreSQL remediation. They are not documentation-preparation reruns. The integration commands used a temporary process-scoped database target pointing to `forgestruct_sprint15_verify_20261209`; they did not use `forgestruct`.

| Command / check | Recorded result |
|---|---|
| `uv run pytest tests/unit/services/test_csv_extraction_parser.py tests/unit/services/test_csv_asset_extraction.py tests/unit/services/test_csv_extraction_paging.py tests/unit/test_processing_operation_executor.py -q` | **52 passed**. Covers parser semantics/bounds, storage copy/source immutability, paging, executor dispatch/failure classification. |
| `uv run pytest tests/integration/test_csv_extraction_api_integration.py tests/integration/test_file_activity_api_integration.py tests/integration/test_processing_operation_completion_integration.py tests/integration/test_processing_operation_lease_integration.py tests/integration/test_processing_operation_worker_failure_integration.py tests/integration/test_processing_operation_worker_concurrency_integration.py -q` | **38 passed**. This command covers CSV API/worker, file activity, completion, lease, failure, and concurrency integration behavior. |
| `uv run pytest -q` | **742 passed, 16 skipped**, no failures. Skips require symbolic-link support unavailable on Windows. The suite was run serially against the isolated disposable database. |
| `uv run ruff check backend/app/schemas/csv_extraction.py tests/integration/test_csv_extraction_api_integration.py` | Passed on the two remediation-edited Python files. The earlier full feature Ruff check over all changed Python files also passed; its exact full file list is in Sprint 15 package 01. |
| `uv run ruff format --check backend/app/schemas/csv_extraction.py tests/integration/test_csv_extraction_api_integration.py` | Passed on the two remediation-edited Python files. The earlier full feature format check over all changed Python files also passed; see Sprint 15 package 01. |
| `uv run mypy backend` | Passed; no issues in 105 backend source files. |
| `npm --prefix 'apps/web' run 'test'` | **54 passed**, 0 failed across 11 test files. |
| `npx --prefix 'apps/web' 'tsc' '--noEmit' '-p' 'apps/web/tsconfig.app.json'` | Passed, exit code 0. |
| `npm --prefix 'apps/web' run 'build'` | Passed; TypeScript and Vite production build succeeded, 109 modules transformed. |
| `git diff --check` | Passed with no output in the recorded verification. It checks tracked diffs, not the content/whitespace of untracked Markdown files. |
| Disposable DB Alembic `current` → `downgrade -1` → `upgrade head` | Succeeded; returned to parent revision then reapplied `e2a41d8c6b7f`. Schema catalog checks confirmed tables/constraints/indexes and operation type check. |

The remediation summary records a focused command covering these six integration files and 38 passes. The literal PowerShell environment-assignment wrapper was not retained in the available report; the command shown is the expanded `uv run pytest` file-list invocation, and the actual run temporarily selected the disposable DB then restored the prior process environment. Passwords and connection URLs are intentionally omitted.

### Earlier failure record and attribution boundary

Before PostgreSQL startup, integration setup reported the sanitized connection error `ConnectionRefusedError: [WinError 1225] The remote computer refused the network connection`; those tests failed before reaching database assertions. The earlier full run recorded `550 passed, 16 skipped, 31 failed, 159 errors`. A later serial run with PostgreSQL available recorded 742 passed and 16 skipped. The prior retained report did not preserve all 31 individual failure traces, so it is not possible to attribute each earlier failure test-by-test from the current evidence. The later all-green run is evidence of current suite behavior in the disposable DB; it does not retroactively identify each earlier failure cause.

## Known limitations and deferred scope

- Input support is intentionally comma-delimited UTF-8/UTF-8-BOM only; no TSV, semicolon dialect, delimiter sniffing, or arbitrary legacy encoding.
- Parser rows are materialized in memory within configured logical/output ceilings; Python object overhead is not directly capped, and timeout checks are cooperative at record boundaries.
- The storage object's actual copied size is checked after copying; copy itself has no storage-backend hard cap in this implementation.
- CSV POST follows duplicate conflict semantics rather than replay-idempotent semantics. Manual retry UX is not added, though worker retries remain durable.
- No CSV-to-XLSX transformation, spreadsheet editing, formula evaluation, formula-safe export, extraction versioning, embeddings/vector search, cross-format retrieval, AI provider, OCR, generic processing redesign, auth/session redesign, deployment/CI/CD, or unrelated refactor is included.
- Downgrade intentionally deletes CSV operations/results; only a dedicated disposable database was downgraded. The development database was not migrated or downgraded.
- The handoff does not independently verify the post-documentation database state or re-execute any tests. The recorded read-only query stated the disposable DB remained at head and development remained at the parent revision.

## Review materials

Complete implementation diffs/source and test files are preserved in:

- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_01.md` — original Git snapshot, inventory, and pre-remediation verification ledger. Its former blocker claims are superseded by this handoff's later remediation evidence.
- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_02.md` — parser, configuration, storage access, admission, models, schemas, API, and authorization source. Its row response schema excerpt predates `ConfigDict(from_attributes=True)`; the corrected current excerpt is above.
- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_03.md` — shared-worker dispatch, fencing/completion, full migration, and activity integration.
- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_04.md` — current CSV upload/status/activity/results UI and frontend test coverage.
- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_05.md` — parser/storage/paging tests and integration coverage map; its pre-remediation integration outcome is superseded above.
- `docs/reviews/SPRINT_14_FINAL_REVIEW_HANDOFF.md` and `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md` through `..._05.md` — Sprint 14 behavior and original verification.
