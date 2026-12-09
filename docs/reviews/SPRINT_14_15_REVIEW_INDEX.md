# ForgeStruct Sprint 14–15 Independent Review Index

**Purpose:** orientation document for a senior-engineer review of two distinct milestones whose implementation artifacts currently coexist in one uncommitted worktree. Sprint 14 and Sprint 15 are not one combined feature release, and the present Git status is not clean.

## Milestones at a glance

| Milestone | User-facing outcome | Core architecture contribution | Review handoff |
|---|---|---|---|
| **Sprint 14 — File Activity** | A user can revisit durable registration, processing, and XLSX-to-CSV transformation status for a file and follow links to existing workflows. | Read-only authorized aggregation over existing authoritative records; no activity table or change to project-files pagination. | `SPRINT_14_FINAL_REVIEW_HANDOFF.md` |
| **Sprint 15 — CSV Extraction** | A writer can admit CSV extraction, monitor the shared worker operation, and readers can page through extracted text rows. | Bounded deterministic UTF-8/BOM parser; durable operation, storage abstraction, PostgreSQL metadata/rows, lease-fenced atomic completion, and migration. | `SPRINT_15_FINAL_REVIEW_HANDOFF.md` |

Sprint 15 builds on the durable processing-operation worker introduced earlier and extends it with `csv_extraction`. It also integrates with Sprint 14 by surfacing that operation in the existing generic processing branch of the activity feed. The activity feed remains a separate Sprint 14 capability; CSV extraction adds no duplicate activity store and does not revise Sprint 14's source semantics.

## Known repository/Git snapshot

The recorded current snapshot for this handoff task:

- Branch: `main`; upstream: `origin/main`; no ahead/behind marker.
- HEAD: `53821931f430181155aca5a4a0dd3abd121b0517`.
- Before creating these three documents: 17 modified tracked files, 37 untracked paths, and no staged changes. `git diff --stat`: 17 files, 667 insertions, 39 deletions; untracked file contents are excluded from that stat.
- After creating the three requested Markdown files: the tracked diff remains 17 files; there are 40 untracked paths (the prior 37 plus these three docs), no staged changes. The standard short status collapses untracked directories, so `?? docs/reviews/` represents prior and newly added review docs together.
- The worktree is **not clean**. The Sprint 14 and Sprint 15 implementation files coexist here; they have not been staged, committed, or pushed as part of this handoff. No reset, clean, deletion, or Git-history modification was performed.

Recorded expanded `git status --short --branch --untracked-files=all` after the handoff documents were created:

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
?? docs/reviews/SPRINT_14_15_REVIEW_INDEX.md
?? docs/reviews/SPRINT_14_FINAL_REVIEW_HANDOFF.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_02.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_03.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_04.md
?? docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_05.md
?? docs/reviews/SPRINT_15_FINAL_REVIEW_HANDOFF.md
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

The untracked inventory at final handoff consists of the five existing Junie plans; the CSV migration and CSV backend/frontend/test additions; the Sprint 14 activity source/tests; the Sprint 13 and Sprint 14 review artifacts; the five Sprint 15 numbered review packages; and these three handoff files. `SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_01.md` captured an earlier review-start inventory of 32 paths before its five numbered package files existed. The current pre-handoff inventory was 37; the three handoff paths bring it to the 40 entries shown in the expanded status above.

## Sprint ownership and changed-file attribution

Git status gives a cumulative tree against HEAD, not separate Sprint 14 and Sprint 15 commits. Some tracked files were extended by both sprints; do not treat the current `M` list as Sprint 15-only or as a clean isolated diff.

### Sprint 14 feature files

Original Sprint 14 tracked modifications (as recorded in its package):

- `apps/web/src/api/files.ts`
- `apps/web/src/api/generated/schema.d.ts`
- `apps/web/src/app/routes.tsx`
- `apps/web/src/features/files/project-files-page.tsx`
- `backend/app/main.py`

Sprint 14 activity additions:

- `backend/app/api/file_activity.py`
- `backend/app/schemas/file_activity.py`
- `backend/app/services/file_activity.py`
- `apps/web/src/features/files/file-activity-page.tsx`
- `apps/web/src/features/files/file-activity-page.test.tsx`
- `apps/web/src/features/files/project-files-page.test.tsx`
- `tests/integration/test_file_activity_api_integration.py`

The current activity integration test also contains Sprint 15 CSV visibility coverage. The current API wrapper, generated schema, routes, project-file page, and app router are shared/overlapping files.

### Sprint 15 feature files

Tracked files modified in the cumulative Sprint 15 snapshot include:

- `alembic/env.py`
- `apps/web/src/api/extractions.ts`, `apps/web/src/api/files.ts`, `apps/web/src/api/generated/schema.d.ts`
- `apps/web/src/app/routes.tsx`
- `apps/web/src/features/files/extraction-results-page.tsx`, `apps/web/src/features/files/project-files-page.tsx`
- `apps/web/src/features/processing/processing-status-page.tsx` and its test
- `backend/app/core/config.py`, `backend/app/main.py`, `backend/app/models/__init__.py`, `backend/app/models/enums.py`, `backend/app/models/file_asset.py`
- `backend/app/services/processing_operation_completion.py`, `backend/app/services/processing_operation_executor.py`
- `tests/unit/test_processing_operation_executor.py`

Sprint 15 CSV additions include migration `alembic/versions/e2a41d8c6b7f_add_csv_extraction.py`; CSV model, API, schemas, extraction/admission/storage services; CSV extraction result component and tests; CSV API integration and parser/storage/paging unit tests. Exact path inventory is in the Sprint 15 handoff and original package 01. The two database-remediation edits are in the untracked `backend/app/schemas/csv_extraction.py` and `tests/integration/test_csv_extraction_api_integration.py`.

## Verification state and evidence hierarchy

### Sprint 14 recorded results

- Focused `tests/integration/test_file_activity_api_integration.py`: **2 passed**.
- Full backend: **705 passed, 16 skipped**, no failures (skips require symbolic-link support unavailable on Windows).
- Ruff check/format, `mypy backend`, 46 frontend tests, app-scoped TypeScript check, production build, and `git diff --check`: passed at the Sprint 14 review point.
- Details and caveats: `SPRINT_14_FINAL_REVIEW_HANDOFF.md`.

### Sprint 15 post-remediation recorded results

- Focused CSV/activity/worker/completion integration group: **38 passed** against the isolated disposable PostgreSQL database.
- Full serial backend suite: **742 passed, 16 skipped**, no failures.
- Ruff/format, `mypy backend` for 105 files, 54 frontend tests, TypeScript, production build, and live migration downgrade/re-upgrade: passed as recorded.
- The initial Sprint 15 package correctly reports earlier PostgreSQL refusal and earlier failed suite; the later remediation run supersedes those blocker results. It does not preserve per-test traces for the earlier 31 failures, so they cannot all be individually attributed after the fact.
- No tests or migration were rerun for preparing these handoff documents.

## Existing review/support documents to provide Claude

Recommended reading order:

1. `docs/reviews/SPRINT_14_15_REVIEW_INDEX.md` — this orientation.
2. `docs/reviews/SPRINT_14_FINAL_REVIEW_HANDOFF.md` — Sprint 14 claims, exact guarantees, and verification.
3. `docs/reviews/SPRINT_15_FINAL_REVIEW_HANDOFF.md` — post-remediation Sprint 15 source-level flow, schema, verification, and limits.
4. `docs/reviews/SPRINT_14_INDEPENDENT_REVIEW_PACKAGE_01.md` through `..._05.md` — complete activity implementation and tests.
5. `docs/reviews/SPRINT_15_INDEPENDENT_REVIEW_PACKAGE_01.md` through `..._05.md` — complete CSV source/diffs/tests. Read package 01's test/database ledger as the pre-remediation snapshot only; the Sprint 15 final handoff documents the later verification and two fixes.
6. `docs/reviews/SPRINT_13_FINAL_REVIEW_PACKAGE.md` and `SPRINT_13_SUPPLEMENTAL_SOURCE_APPENDIX.md` — preceding product/architecture context.
7. `docs/ARCHITECTURE.md`, `docs/DATA_FLOW.md`, `docs/SECURITY.md`, `docs/ROADMAP.md`, and `.junie/plans/sprint-14-file-activity.md` — architecture/security and planned-scope context; roadmap milestone labels may be stale relative to implemented work.

The numbered review packages reproduce complete relevant source or diffs and tests. The two final handoffs summarize the most important design/evidence facts so review can begin without treating package summaries as test execution.

## Remaining limitations and deferred work

- Sprint 14 activity is current durable state, not a transition/audit log or multi-request snapshot.
- Sprint 15 deliberately supports comma CSV in UTF-8/UTF-8-BOM only; parser deadline and memory ceilings have the cooperative/object-overhead caveats described in its handoff.
- No manual retry UI, persistent authentication redesign, CSV spreadsheet export/editing, formula evaluation, AI providers, embeddings/search/RAG, OCR, deployment/CI/CD, or unrelated processing-framework redesign was delivered by these two slices.
- Migration downgrade deletes CSV operation/result data; only the disposable verification database was downgraded. Development database `forgestruct` was recorded at `4d91c73a8ef2`; disposable DB `forgestruct_sprint15_verify_20261209` was recorded at `e2a41d8c6b7f`. These are historical verification facts and were not re-queried for this handoff.
- Independent approval for Sprint 15 remains separate and pending; this index does not grant approval.

## Files created by this documentation task

- `docs/reviews/SPRINT_14_FINAL_REVIEW_HANDOFF.md`
- `docs/reviews/SPRINT_15_FINAL_REVIEW_HANDOFF.md`
- `docs/reviews/SPRINT_14_15_REVIEW_INDEX.md`
