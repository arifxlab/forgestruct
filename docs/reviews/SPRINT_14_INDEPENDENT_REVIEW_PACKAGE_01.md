# Sprint 14 Independent Review Package — 1 of 5

## Scope and repository snapshot

This package records the current Sprint 14 File Activity implementation for independent review. It does not modify implementation code, stage files, create commits, push changes, or alter Git history. The existing Junie plans and Sprint 13 review artifacts were left untouched.

Repository snapshot before adding this review package:

- Branch: `main`
- HEAD: `53821931f430181155aca5a4a0dd3abd121b0517`
- Tracked working tree changes: five modified files, listed below.
- Existing untracked files: fourteen, listed below.
- `git diff --stat`: five files changed, 153 insertions and 18 deletions.
- `git diff --check`: passed with no output.

### Exact Git status at snapshot

```text
 M apps/web/src/api/files.ts
 M apps/web/src/api/generated/schema.d.ts
 M apps/web/src/app/routes.tsx
 M apps/web/src/features/files/project-files-page.tsx
 M backend/app/main.py
?? .junie/plans/processing-worker-concurrency-tests.md
?? .junie/plans/sprint-13-frontend-foundation.md
?? .junie/plans/sprint-14-file-activity.md
?? .junie/plans/worker-failure-integration-coverage.md
?? .junie/plans/xlsx-worksheet-to-csv.md
?? apps/web/src/features/files/file-activity-page.test.tsx
?? apps/web/src/features/files/file-activity-page.tsx
?? apps/web/src/features/files/project-files-page.test.tsx
?? backend/app/api/file_activity.py
?? backend/app/schemas/file_activity.py
?? backend/app/services/file_activity.py
?? docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md
?? docs/reviews/SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md
?? tests/integration/test_file_activity_api_integration.py
```

### Changed-file inventory

Modified tracked files:

- `apps/web/src/api/files.ts` — generated-schema types and activity request method.
- `apps/web/src/api/generated/schema.d.ts` — generated OpenAPI path, response schemas, and operation declaration for the endpoint.
- `apps/web/src/app/routes.tsx` — protected file-activity route and import.
- `apps/web/src/features/files/project-files-page.tsx` — Activity link per file; existing list query remains unchanged.
- `backend/app/main.py` — imports and registers the activity router under `/files`.

New Sprint 14 source and test files:

- `apps/web/src/features/files/file-activity-page.tsx`
- `apps/web/src/features/files/file-activity-page.test.tsx`
- `apps/web/src/features/files/project-files-page.test.tsx`
- `backend/app/api/file_activity.py`
- `backend/app/schemas/file_activity.py`
- `backend/app/services/file_activity.py`
- `tests/integration/test_file_activity_api_integration.py`

### Complete existing untracked-file inventory

All fourteen untracked files present before this package was created:

- `.junie/plans/processing-worker-concurrency-tests.md`
- `.junie/plans/sprint-13-frontend-foundation.md`
- `.junie/plans/sprint-14-file-activity.md`
- `.junie/plans/worker-failure-integration-coverage.md`
- `.junie/plans/xlsx-worksheet-to-csv.md`
- `docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md`
- `docs/reviews/SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md`
- `apps/web/src/features/files/file-activity-page.test.tsx`
- `apps/web/src/features/files/file-activity-page.tsx`
- `apps/web/src/features/files/project-files-page.test.tsx`
- `backend/app/api/file_activity.py`
- `backend/app/schemas/file_activity.py`
- `backend/app/services/file_activity.py`
- `tests/integration/test_file_activity_api_integration.py`

The first five paths are Junie plans; the next two are the Sprint 13 review artifacts. They are inventory-only here and were not edited, staged, copied, or deleted. This package adds five new Markdown files under `docs/reviews/`; those are additional untracked deliverables and are not part of the pre-package snapshot above.

## Verification commands and actual results

The following commands were run during the prior Sprint 14 verification session. Results are reported from those executions.

| Command | Actual result |
| --- | --- |
| `uv run ruff format --check backend/app/main.py backend/app/api/file_activity.py backend/app/schemas/file_activity.py backend/app/services/file_activity.py tests/integration/test_file_activity_api_integration.py` | Passed; all five files already formatted. |
| `uv run ruff check backend/app/main.py backend/app/api/file_activity.py backend/app/schemas/file_activity.py backend/app/services/file_activity.py tests/integration/test_file_activity_api_integration.py` | Passed, exit code 0. |
| `uv run mypy backend` | Passed; no issues found in 99 backend source files. |
| `uv run pytest` | Passed; 704 passed, 16 skipped, 0 failed. The skipped tests require symbolic-link creation unavailable in the Windows environment. |
| `npm --prefix apps/web run test` | Passed; all 10 test files and 46 tests passed. |
| `npm --prefix apps/web exec -- tsc --build --pretty false` | Failed with TS5083 because the command resolved a nonexistent repository-root `tsconfig.json`. |
| `npm --prefix apps/web exec -- tsc --noEmit --project apps/web/tsconfig.app.json` | Passed, exit code 0; no output. This is the app-scoped TypeScript check used instead. |
| `npm --prefix apps/web run build` | Passed; TypeScript and Vite production build succeeded, 108 modules transformed. |
| `git diff --check` | Passed, exit code 0; no output. |

Formatting was corrected before this review-package task by adding terminal newlines only to the four new/changed activity Python files. No implementation code was changed while preparing this package.

## Known limitations and deferred behavior

- The feed is a snapshot of durable current operation records, not an audit log of every state transition.
- Cursor pagination is deterministic for a fixed dataset, but it does not provide a database snapshot across requests; concurrently created activity may be observed on a later refresh.
- Legacy file assets without a linked registration operation have no synthetic registration item.
- The activity page does not live-poll; existing operation/status pages retain their own live polling and workflow behavior.
- The cursor is an opaque URL-safe base64 encoding of timestamp, source type, and source UUID; it is not signed or encrypted and does not grant authorization. Each request still passes file membership authorization and applies file-asset filtering.
- No schema migration, duplicate activity table, retry workflow, transition-history storage, auth/session redesign, or AI/RAG work is included.

## Package index

1. `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md` — repository/Git snapshot, verification, limitations, and package index.
2. `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md` — complete backend routing, auth, authorization, schema, and activity-service source.
3. `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md` — complete backend integration test.
4. `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md` — complete frontend activity/API/routes source and generated OpenAPI diff.
5. `SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md` — complete frontend activity and project-files tests.