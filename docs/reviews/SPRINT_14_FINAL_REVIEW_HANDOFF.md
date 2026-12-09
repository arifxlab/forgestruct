# ForgeStruct Sprint 14 — File Activity Final Review Handoff

**Purpose:** self-contained handoff for an independent senior-engineer review of Sprint 14's per-file activity feed. Sprint 14 was reviewed and approved for closure in the recorded project history. This document describes the implementation and evidence; it does not claim that the feed is a transition audit log.

## Review scope and evidence labels

Sprint 14 added a read-only activity view over existing file-registration operations, generic processing operations, and XLSX-to-CSV transformation records. It did not add an activity/event table, change the paginated project-files response, or rewrite the underlying workflows.

- **Implementation facts** below describe the source captured in the Sprint 14 review package.
- **Test evidence** gives outcomes recorded when Sprint 14 was verified; tests were not rerun while preparing this handoff.
- **Guarantees and limitations** distinguish deterministic behavior for fixed data from behaviors the implementation does not promise.
- Complete source and test text is preserved in `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md` through `..._05.md`; see [review materials](#review-materials).

## API and authorization

The endpoint is:

```http
GET /files/{file_asset_id}/activity?limit=50&cursor=<opaque-cursor>
```

`limit` is constrained to `1..100` and defaults to `50`; `cursor` is optional and bounded to 512 characters. A malformed cursor returns `422`. The page is `{ items, limit, next_cursor }`.

Each item uses a common schema with `source_type`, `source_id`, `file_asset_id`, `status`, `created_at`, `updated_at`, `attempt_count`, `last_error_code`, `operation_type`, `ingestion_batch_id`, `processing_operation_id`, `processing_created_at`, `processing_updated_at`, `worksheet_id`, and `output_file_asset_id`. All fields are returned; fields inapplicable to a source are `null`. `source_id` is the authoritative source row ID, not a synthetic event ID.

The router depends on `require_file_asset_reader`. Authorization derives from file → project → workspace membership. Owner, admin, member, and viewer roles may read. The membership check happens before the service query; a missing file and a file outside the caller's membership both produce the same safe `404` envelope. Each query branch and the outer query are scoped to the requested file. The cursor is pagination data, not an authorization credential.

Relevant source: `backend/app/api/file_activity.py`, `backend/app/core/authorization.py`, and `backend/app/main.py` (router registration). The authorization dependency itself was existing shared code; Sprint 14 reused it.

## Activity aggregation and source mapping

`backend/app/services/file_activity.py` constructs one SQLAlchemy `UNION ALL` subquery with three branches:

1. **Registration:** joins `FileRegistrationOperation` to `FileAsset` through `registration_operation_id`; source ID, status, timestamps, attempts, safe error code, and ingestion batch ID come from the registration row.
2. **Ordinary processing:** selects processing operations for the requested file, excluding `XLSX_CSV_TRANSFORMATION`; source ID and lifecycle fields come from `ProcessingOperation`.
3. **XLSX-to-CSV transformation:** selects `XlsxCsvTransformation` joined to its linked `ProcessingOperation`. The item is identified by transformation ID and uses the transformation's `created_at`/`updated_at`; status, attempts, error code, operation type, and separately exposed processing-operation ID/timestamps come from the linked operation. Worksheet and output asset IDs remain transformation fields.

The exclusion in branch 2 and the transformation-only branch prevent one XLSX-to-CSV operation from being emitted twice. There are no per-item follow-up queries. Each feed-page request runs one set-based activity query, in addition to the normal authentication/membership work. The integration test counts SQL statements containing `UNION ALL`; it establishes one such query per feed request, not one query across all cursor pages.

Only safe error codes are selected for the response. Raw error text, file contents, storage keys, staging keys, hashes, and worker lease information are not activity fields. No source-specific timestamp or lifecycle meaning is rewritten to make unlike source types look like the same event.

## Cursor, ordering, and exact guarantees

Ordering is descending by `(source.created_at, source_type, source_id)`. The cursor is canonical unpadded URL-safe Base64 of compact JSON containing the ISO timestamp, source type, and source UUID. Decoding validates canonical encoding, a timezone-aware timestamp, allowed source type, and UUID shape. The outer query applies strict lexicographic `<` continuation predicates matching the descending ordering, then fetches `limit + 1`; it returns at most `limit` rows and emits a cursor from the last returned item only when the extra row proves another page exists.

**The feed guarantees:**

- Deterministic ordering and cursor traversal for a fixed set of source rows, including exact timestamp ties across source types and IDs.
- Each canonical source row is represented once in that fixed set; transformations use their transformation row once, not a second generic processing item.
- Source-owned timestamps and lifecycle meanings are preserved; only safe error codes are exposed.
- Empty history is a successful empty page with `next_cursor: null`; final pages likewise have no next cursor.
- A limit/cursor request cannot bypass file authorization or file scoping.

**The feed does not guarantee:**

- A transition history or audit log. It reports the current durable operation state when read; it does not store each `pending → processing → retry_wait → failed/completed` transition.
- A database snapshot spanning multiple HTTP requests. New rows created while a caller is paging can be observed on a later refresh and do not belong to a transactionally frozen multi-page view.
- A signed or encrypted cursor. It is an opaque-format pagination value, not secret or tamper-proof; invalid values are rejected, and every request is independently authorized.
- A synthetic registration item for legacy assets that lack a registration-operation link.

## Frontend behavior

`apps/web/src/features/files/project-files-page.tsx` adds an Activity link for each file. The existing project-files list query and response pagination remain unchanged. The new route, `/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/activity`, is nested under the existing `ProtectedRoute`/`AppShell`. `apps/web/src/features/files/file-activity-page.tsx` uses TanStack Query, shows loading/empty/error states, displays title/status/timestamps/attempts/safe error code, and provides cursor-based Previous/Next navigation.

Links lead to existing workflows:

- Registration → existing registration status route.
- Ordinary processing → existing processing-operation status route.
- XLSX-to-CSV transformation → existing transformation status/download route.

The activity page itself does not live-poll. The linked status/workflow pages retain their existing polling and behavior. Client route protection improves navigation but is not the security boundary; the API authorization dependency is.

## XLSX-to-CSV lifecycle visibility

Canonical admission in `backend/app/services/xlsx_csv_transformation_admission.py` writes the linked `ProcessingOperation` and `XlsxCsvTransformation` in the same transaction before returning. The transformation row has a non-null unique foreign key to its operation. Claiming, retry/failure transitions, and completion update the existing operation and do not remove the transformation row. The activity transformation branch has no status filter and joins the linked operation; therefore canonical admissions remain represented while the linked operation is `pending`, `processing`, `retry_wait`, `failed`, or `completed`. The query omits a manually/out-of-band-created transformation-type operation that has no transformation row; the canonical admission path is the basis of the lifecycle guarantee.

`tests/integration/test_file_activity_api_integration.py` seeds a linked pair for each of those five statuses. It asserts every transformation appears exactly once as `xlsx_csv_transformation`, carries the expected linked operation ID/status and transformation timestamps, and never appears as a generic processing item. It also traverses five transformations with tied timestamps using pages of `2, 2, 1`, asserting deterministic order and no missing or duplicate transformation IDs.

## Test evidence and recorded verification

These are historical execution results, not tests run during handoff preparation.

| Command | Recorded result |
|---|---|
| `uv run pytest tests/integration/test_file_activity_api_integration.py -q` | **2 passed.** Includes authorization/source aggregation, cursor ties, and the five transformation lifecycle states described above. |
| `uv run pytest -q` | **705 passed, 16 skipped, 0 failed.** The skipped tests required symbolic-link support unavailable in the Windows environment. |
| `uv run ruff check backend/app/main.py backend/app/api/file_activity.py backend/app/schemas/file_activity.py backend/app/services/file_activity.py tests/integration/test_file_activity_api_integration.py` | Passed. |
| `uv run ruff format --check backend/app/main.py backend/app/api/file_activity.py backend/app/schemas/file_activity.py backend/app/services/file_activity.py tests/integration/test_file_activity_api_integration.py` | Passed. |
| `uv run mypy backend` | Passed; no issues in 99 backend source files at that Sprint 14 verification point. |
| `npm --prefix apps/web run test` | **46 passed** across 10 test files. |
| `npm --prefix apps/web exec -- tsc --noEmit --project apps/web/tsconfig.app.json` | Passed; app-scoped TypeScript check. A root-level build-mode attempt failed because there is no repository-root `tsconfig.json`; the app-scoped command is the successful check. |
| `npm --prefix apps/web run build` | Passed; Vite production build, 108 modules transformed. |
| `git diff --check` | Passed at the Sprint 14 review point. |

The integration test source also asserts that outsider and missing-file requests have matching safe `404` responses, empty history returns no next cursor, invalid cursor/limit inputs return `422`, raw error text is absent, exact common response fields are present, and timestamp ties traverse without omissions/duplicates.

## Architecture and security decisions

- Additive read model over PostgreSQL's authoritative registration/processing/transformation rows; no duplicated activity persistence or migration.
- PostgreSQL remains the source of truth; the activity query is not a cache or worker event stream.
- A set-based query avoids N+1 lookups; stable source IDs break timestamp ties.
- File membership is re-derived per request and inaccessible files are concealed as missing.
- Only existing safe error codes are exposed. Activity records contain identifiers and lifecycle metadata, not asset contents or storage internals.
- Existing project-file pagination, operation status polling, transformation behavior, and extraction flows remain unchanged.

## Known limitations and deferred behavior

The feed is current-state visibility rather than transition auditing and is not a multi-request database snapshot. It does not add manual retry UX, persistent browser authentication across reload, production proxy/security hardening, deployment changes, or AI/RAG features. Those are outside the Sprint 14 implementation and are not claimed as supported by this feed.

## Review materials

The detailed source and tests are preserved in:

- `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md` — snapshot, verification, limitations, and package map.
- `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md` — complete relevant backend/auth source, response schema, and activity query/cursor implementation.
- `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md` — complete backend activity integration test.
- `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md` — frontend API/routes/page and generated contract additions.
- `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md` — complete activity and project-files frontend tests.
- `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_03.md` and `..._05.md` — later CSV integration into the shared activity feed and its tests; the package's original PostgreSQL-blocked test report is superseded by the later Sprint 15 remediation results in `SPRINT_15_FINAL_REVIEW_HANDOFF.md`.
