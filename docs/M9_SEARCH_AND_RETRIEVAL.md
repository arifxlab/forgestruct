# M9 — Search and Retrieval

**Status:** Implemented; verification results are recorded below.

**Scope:** Authenticated, project-scoped lexical search over persisted extraction results.

**Search engine:** PostgreSQL full-text search; no separate search service or external API.

## Architecture and indexing lifecycle

Search reads the existing extraction tables directly:

| Format | Searchable persisted source | Result location |
|---|---|---|
| PDF | `pdf_extraction_pages.text` | Page number |
| DOCX | `docx_extraction_blocks.text` and table data | Block sequence and kind |
| XLSX | Cell value, formula, and cached value | Worksheet and cell reference |
| CSV | Row cells | Row sequence |
| TXT | `txt_extraction_lines.text` | Line sequence |

The source extraction rows are the index records and source of truth. PostgreSQL expression GIN indexes are maintained in the same transaction as the underlying extraction/file rows; M9 adds TXT-line and filename expression indexes in Alembic revision `a9f11c72e6d4`. There is no asynchronous search-index job, duplicate search record, Redis dependency, or separate search lifecycle to reconcile. Existing extraction replacement, transaction rollback, and durable processing-operation retries govern whether new content becomes visible.

Search requires `file_assets.status = 'available'`. When an extraction links a processing operation, the search query also requires that operation to be `completed`; legacy extraction rows with no operation link remain searchable if their file is available. Failed or incomplete linked operations therefore do not expose content. Extraction writes and GIN maintenance commit atomically, so a failed write cannot leave a partial search index.

Deletion changes the file to tombstoned/deleted state before physical purge; the status predicate excludes it from search immediately. The existing purge workflow removes PDF, DOCX, XLSX, CSV, and TXT extraction roots (and their dependent rows) after storage deletion has completed. It does not leave a searchable text copy behind.

## PostgreSQL full-text behavior

- Text uses the PostgreSQL `simple` text-search configuration. It tokenizes text but does not apply language-specific stemming or stop-word removal.
- Queries use the parameterized `websearch_to_tsquery('simple', ...)` syntax. Terms are combined as web-style searches and quoted text supports phrase queries; punctuation-only input may produce no matches.
- Content and original filename vectors are both searchable. Filename punctuation is normalized into token separators before vectorization, and the same expression is protected by a dedicated GIN index.
- The relevance score is the greater of `ts_rank_cd` for the extraction content and filename. Results sort by descending score, file UUID, format, and source-row UUID for deterministic ties.
- `ts_headline` generates a context snippet with `<b>` match markers. The API truncates it to 280 characters; the frontend turns only those markers into React `<mark>` nodes and renders all other content as text.
- SQLAlchemy expressions and bound query parameters are used throughout; query text is trimmed and constrained to 1–256 non-null characters before database execution.

## Search API

`POST /projects/{project_id}/search` requires an authenticated user and the existing project-reader authorization dependency. Project ID, available-file status, completed-operation state, and optional format are all applied by the database query; unauthorized projects are rejected before search and documents are not fetched then filtered in application memory. The response exposes filenames and extraction metadata but never storage paths, storage keys, or raw document rows.

Request fields:

| Field | Rules |
|---|---|
| `query` | Trimmed, 1–256 characters, NUL rejected |
| `format` | Optional `pdf`, `docx`, `xlsx`, `csv`, or `txt` |
| `limit` | Optional integer from 1 to 50; defaults to 25 |
| `offset` | Optional integer from 0 to 5,000; defaults to 0 |

Example request:

```json
{
  "query": "\"service boundary\" recovery",
  "format": "pdf",
  "limit": 25,
  "offset": 0
}
```

Each response contains the normalized query, requested format, effective `limit` and `offset`, `has_more`, `next_offset`, and `items`. An item contains `file_id`, `file_name`, `format`, source `location`, bounded `excerpt`, relevance `score`, `extractor_version`, and `extracted_at`. `next_offset` is populated only when another page exists. Validation failures use FastAPI's standard 422 response.

## Frontend behavior

The project-files search panel uses the centralized API client and TanStack Query infinite queries. Search starts on form submission; changing the submitted terms or format changes the query key, and the query signal is forwarded to `fetch` so obsolete requests can be aborted. The UI provides loading, empty, error, and no-results states, links to the existing extraction view, displays source and provenance metadata, and loads additional pages on demand. Search text is rendered as React text rather than inserted as HTML.

## Consistency, retries, and recovery

There is no independently persisted search document or indexing task to retry. Extraction processors persist extraction metadata and child content under the existing durable operation/transaction lifecycle; database expression indexes update automatically on insert, update, and delete. Retrying or replaying an extraction follows the existing processing-operation idempotency and replacement behavior, and duplicate extraction records are prevented by existing uniqueness constraints.

To diagnose missing or stale results, first check the file's availability, the linked processing operation's terminal status, and the persisted extraction record. A failed operation is recovered using the existing processing-operation retry/recovery procedures, not by enqueueing a search task. If PostgreSQL index corruption is independently suspected, a database operator can verify the relevant query plan and schedule a PostgreSQL `REINDEX INDEX CONCURRENTLY` for the named GIN index; M9 does not automatically reindex or mask database corruption.

## Migration and verification

Revision `a9f11c72e6d4` follows `c8d41e7f2a90` and creates:

- `ix_txt_extraction_lines_search_vector` on `to_tsvector('simple', text)`.
- `ix_file_assets_filename_search_vector` on `to_tsvector('simple', regexp_replace(original_filename, '[^[:alnum:]]+', ' ', 'g'))`.

The earlier extraction-content GIN indexes remain unchanged. Downgrade drops only the two M9 indexes. Use a disposable PostgreSQL database for migration and integration verification:

```powershell
uv run alembic upgrade head
uv run alembic check
uv run python -m scripts.run_backend_tests -q tests/unit/test_deleted_asset_visibility.py
uv run python -m scripts.run_backend_tests -q tests/integration/test_project_search_service_integration.py tests/integration/test_project_search_api_integration.py tests/integration/test_file_deletion_integration.py
```

Frontend verification runs from `apps/web` with `npm test -- --run` (or `npm test`) and `npm run build`. The project-level quality gates are in [`TESTING.md`](TESTING.md).

## Performance and security audit

The query unions bounded, format-specific extraction sources and returns only result metadata and a bounded headline rather than raw source rows. Page size is capped at 50 and offset at 5,000. GIN expression indexes support the matching text predicates; integration tests use `EXPLAIN` with sequential scans disabled to assert index eligibility for PDF content, TXT lines, and filenames. This verifies index availability and planner use for representative predicates, not production-scale latency or the plan chosen for every union/authorization combination.

Authorization is enforced by `require_project_reader` and project/status/operation conditions in SQL. Query length and pagination bounds constrain request work; parameterized `websearch_to_tsquery` avoids SQL injection. Results omit private storage metadata. Snippets use React text nodes and controlled match markers rather than HTML injection. No caching or additional infrastructure was introduced.

## Known limitations

- Search is lexical only; semantic/vector and hybrid retrieval, OCR, fuzzy matching, and stemming are not included.
- Only persisted PDF, DOCX, XLSX, CSV, and TXT extraction data is searchable; unsupported formats and unprocessed files are not.
- The `simple` configuration is language-neutral and may not produce the linguistic behavior expected for every language.
- Offset pagination can shift under concurrent content changes and intentionally cannot address offsets above 5,000.
- No production corpus, concurrency/load benchmark, browser end-to-end search run, or production `EXPLAIN ANALYZE` workload is claimed; the verification record below reports the actual automated checks.

## Verification record — 2026-12-16

- PostgreSQL search/API/deletion unit and integration tests: **21 passed**; the migration was downgraded from `a9f11c72e6d4` to `c8d41e7f2a90`, upgraded to head, and `alembic check` reported no drift.
- Full backend regression suite: **1,009 passed, 15 skipped** in 50.11 seconds. The only skips were Windows symbolic-link cases unavailable on this runner.
- Frontend suite: **115 tests passed**; the TypeScript/Vite production build and generated OpenAPI contract check passed.
- Scoped Ruff checks passed for all 10 changed Python files; Ruff format check passed for all 10 files.
- `mypy backend` passed for 154 source files; mypy on the four affected test files passed.
- `git diff --check` passed. Representative PostgreSQL `EXPLAIN` tests confirmed planner eligibility of the PDF, TXT, and filename GIN indexes; no production latency claim is made.