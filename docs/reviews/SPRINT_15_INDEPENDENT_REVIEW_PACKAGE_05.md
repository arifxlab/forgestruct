# Test Evidence — Complete Source Links and Coverage Map

This appendix points to the complete current test files in the checkout. The linked files are the complete source, not excerpts; package 01 records exact commands and execution outcomes. Integration test collection is not execution, and the PostgreSQL-backed cases did not reach their assertions in the recorded run.

## Unit-test sources

| Complete source | Review coverage |
|---|---|
| [`test_csv_extraction_parser.py`](../../tests/unit/services/test_csv_extraction_parser.py) | Comma parsing, escaped quotes, CRLF/LF, embedded quoted newlines, UTF-8/BOM, blank and ragged records, Unicode, empty files, malformed quoting, invalid encoding, formula-like strings remain strings, every input/rows/columns/cells/cell/output bound, and timeout code. |
| [`test_csv_asset_extraction.py`](../../tests/unit/services/test_csv_asset_extraction.py) | Storage abstraction copy into temporary location; original bytes unchanged; temp copy removed; actual copied size checked even when metadata declares smaller size. |
| [`test_csv_extraction_paging.py`](../../tests/unit/services/test_csv_extraction_paging.py) | Exclusive cursor ordering, `limit + 1`, final/empty page, no rows before completed status, missing operation. |
| [`test_processing_operation_executor.py`](../../tests/unit/test_processing_operation_executor.py) | Full current file includes the Sprint 15 tests at the CSV dispatch and failure-classification cases; also retains existing worker lease/cancellation tests. The exact modified-file diff contains 76 new lines. |

The focused command executed successfully:

```text
uv run pytest tests/unit/services/test_csv_extraction_parser.py tests/unit/services/test_csv_asset_extraction.py tests/unit/services/test_csv_extraction_paging.py tests/unit/test_processing_operation_executor.py -q
52 passed in 1.89s
```

## CSV API/worker integration test source

Complete file: [`test_csv_extraction_api_integration.py`](../../tests/integration/test_csv_extraction_api_integration.py).

The six collected CSV test cases cover:

1. Admission → shared-worker dispatch → completed metadata and sequenced rows; CSV formula text remains text; one-operation duplicate admission conflict; stored source hash/bytes unchanged.
2. Malformed input transitions to `failed` with `CSV_MALFORMED`, no content-bearing error, and no extraction metadata.
3. Unsupported encoding returns `CSV_UNSUPPORTED_ENCODING` and no result.
4. Oversized input returns `CSV_INPUT_LIMIT_EXCEEDED` and no result.
5. Missing storage object maps to retryable `CSV_EXTRACTION_FAILED` / `retry_wait`.
6. API behavior covers writer admission, viewer read-only access, viewer result reads, outsider and missing-asset concealed 404, pending/not-ready conflict, page-size validation, ordered pages, empty cursor tail, and duplicate POST conflict.

The direct invocation recorded six setup errors before any test assertions. A later collect-only invocation collected eight total cases when combined with the activity file; it ran none. The reports differ in selected/error counts, but both establish that collection did not validate endpoint/database behavior. See package 01 for the exact commands and sanitized exception.

## File activity integration test source

Complete file: [`test_file_activity_api_integration.py`](../../tests/integration/test_file_activity_api_integration.py).

The first test covers registration, PDF/DOCX operations, a CSV operation, and an XLSX-to-CSV transformation in the common activity feed; it asserts empty feed, source timestamps/statuses, safe error fields, cursor ordering and tied timestamp traversal, one set-based UNION query per page, and outsider/missing file 404 equality. The second test covers linked XLSX-to-CSV transformations in `pending`, `processing`, `retry_wait`, `failed`, and `completed`, asserting each appears exactly once as a transformation source, carries its linked operation ID/status and transformation timestamps, never appears generically, and traverses tied timestamp pages without omissions or duplicates.

This integration file did not execute against PostgreSQL in the recorded environment. The source assertions describe intended coverage only until the tests are rerun with a working database.

## Frontend test sources

Complete files are linked in package 04:

- [`csv-extraction-results.test.tsx`](../../apps/web/src/features/files/csv-extraction-results.test.tsx)
- [`project-files-page.test.tsx`](../../apps/web/src/features/files/project-files-page.test.tsx)
- [`processing-status-page.test.tsx`](../../apps/web/src/features/processing/processing-status-page.test.tsx)
- [`file-activity-page.test.tsx`](../../apps/web/src/features/files/file-activity-page.test.tsx)

Recorded suite result: `npm --prefix 'apps/web' run 'test'` — 54 passed, zero failures across 11 test files. Those UI tests use mocked responses and do not replace the blocked API/database integration tests.

## Migration verification boundary

Migration source is reproduced in package 03. `uv run alembic upgrade head --sql` and the explicit-range offline downgrade command generated SQL successfully. The first `downgrade -1 --sql` form failed because offline Alembic requires a revision range. No live upgrade/downgrade was run and no schema state was changed. Do not interpret SQL generation or test collection as migration/integration passes.