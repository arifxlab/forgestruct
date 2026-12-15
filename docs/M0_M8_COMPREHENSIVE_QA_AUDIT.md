# ForgeStruct M0–M8 Comprehensive QA Audit

> **Status:** The initial audit below is retained as historical evidence. Its final verdict and the Ruff/Alembic findings are superseded by the final stabilization addendum at the end of this document.

- **Audit date:** 2026-12-15
- **Baseline:** `022c2ebed592a8f6d371983b83f4648e0aedbb04` (`origin/main` at audit start and after final fetch)
- **Working copy:** Isolated worktree `junie/m0-m8-qa-audit`; original checkout was not edited.

**Historical verdict (superseded):** **PASS WITH LIMITATIONS** — see the final stabilization addendum for the current acceptance decision.

## Executive assessment

ForgeStruct’s current M0–M8 implementation is supported by passing backend and frontend suites, focused browser evidence from the prior M6 closeout at this same baseline, and the partial Edge replay described below. PostgreSQL remains authoritative for durable operations, Redis and workers are execution infrastructure, and the deterministic file paths work with `AI_PROVIDER=none`. Cross-project authorization, output-download authorization, HTML escaping, deletion revocation, lease recovery, fencing, and retry behavior have automated coverage.

One M6 frontend defect was found and fixed: file-activity links for five registered transformations routed to the processing-operation page using a transformation-record ID. The regression test failed for all five pairs before the fix and passes after it. No critical or high-severity security or data-loss code defect was established.

This is not a production-readiness approval. M0 and M2 are still `In Progress` in the roadmap. The local CI workflow, complete staging/orphan cleanup and automated storage/database reconciliation are not delivered. The audit supports proceeding with M9 feature development while retaining these limitations as operational work; it does not support declaring M0/M2 complete or the platform production-ready.

## Scope and environment

- Audited the isolated checkout after fetching `origin`; `HEAD` and `origin/main` both resolved to `022c2ebed592a8f6d371983b83f4648e0aedbb04`. The earlier M8 implementation commit is an ancestor of this baseline.
- Runtime: Python 3.12.14, Node.js 24.19.0, npm 11.17.0, PostgreSQL 17.12. Redis was a separate disposable QA service.
- Database: fresh, disposable PostgreSQL database on the isolated QA service; migrations applied to head. No user or production database was used.
- Browser: Microsoft Edge with the authenticated local application and a newly created QA owner/workspace/project. The AI provider was `none`; the mock provider was exercised through the integration suite. No live or paid Gemini request was made.
- The repository contains `uv.lock` and the frontend npm lockfile. No `.github/workflows` files or application `Dockerfile` were found. Existing Compose infrastructure is present.
- Dependencies were already installed in the isolated checkout. A fully clean clone followed by fresh dependency installation was not performed; M0 clean-checkout verification therefore remains outstanding.

## Milestone-by-milestone assessment

| Milestone | Assessment | Evidence and remaining work |
|---|---|---|
| M0 — Engineering Foundation | **Partial — retain In Progress** | Python/Node lockfiles, configuration examples, Compose infrastructure, tooling, and developer documentation exist. The roadmap itself lists clean-checkout verification, consolidated docs, a GitHub Actions workflow, and a final production-oriented workflow as remaining. No CI workflow or app `Dockerfile` exists in the checkout. |
| M1 — Backend Foundation | **Completed; verified** | FastAPI startup, async PostgreSQL, Alembic, Redis, authentication, and health routes were exercised. `GET /health/live` returned `alive`; `GET /health/ready` returned `ready` with database, Redis, and storage all `available`. The full suite passed after isolating worker processes. |
| M2 — File Management Foundation | **Partial — retain In Progress** | Authenticated upload/registration, project ownership, SHA-256 metadata, storage, listing, deletion/purge, and access revocation are covered by integration tests; prior M6 browser evidence covered authenticated upload and file workflows. The current Edge replay was blocked at registration. Roadmap gaps remain: deployment worker supervision, automated staging/abandoned-upload cleanup, automated storage/database reconciliation, full interruption/ambiguous-commit recovery testing, repair tooling, a complete authenticated file-management API, and additional storage backends. |
| M3 — File Intelligence and Format Detection | **Implemented; closeout pending** | Signature/content detection and unsupported-format behavior are covered by the passing suite. Detection does not treat an extension or declared MIME type as authoritative. The roadmap correctly distinguishes recognition from full extraction support. |
| M4 — PDF Intelligence | **Implemented; Sprint 7 closeout pending** | PDF extraction, persistence, lifecycle, malformed-input handling, and source association are covered by unit/integration tests. OCR, scanned-document recognition, and image extraction remain explicitly deferred, not M4 defects. PDF was not exercised in the browser journey. |
| M5 — Document Processing and Extraction | **Completed** | PDF, DOCX, XLSX, CSV, and TXT extraction use durable operations and provenance. Full backend tests cover format-specific and failure paths; the prior M6 browser report includes XLSX extraction. The current Edge replay did not reach extraction. |
| M6 — Transformation Engine | **Completed; one frontend defect fixed** | The eight-pair contract is registered and tested. The prior M6 closeout at this same baseline records representative browser transformations, XLSX/HTML downloads, and JSON integration output. See the M6 defect entry and journey results below. |
| M7 — Asynchronous Processing | **Completed with documented operational limits** | Database-backed claims, retries, leases, recovery generations, stale-worker fencing, failure paths, dashboards, and metrics passed the suite. Deployment process supervision, alerting, Prometheus export, and broader orchestration remain deferred. A deliberate mid-operation kill-and-restart was not performed. |
| M8 — AI Integration | **Completed with provider-verification limits** | The deterministic mock provider completed a durable analysis; integration assertions now verify persisted provider model and JSON usage metadata. The browser confirmed `AI_PROVIDER=none` does not block deterministic workflows. No live Gemini call was made; global cross-worker quota coordination and hard token billing remain deferred. |

## Cross-milestone workflow results

| Journey | Result | Evidence |
|---|---|---|
| A — File intake | **Partial in this audit; prior M6 browser evidence** | The current Edge run authenticated, opened the QA workspace, created a project, and showed the AI-disabled state. Upload was accepted, but registration ended in `needs_attention` with `staging_object_missing` while several QA registration workers remained registered. The M6 closeout at this same baseline records successful authenticated upload/registration and checksum-preserving browser coverage. |
| B — Document extraction | **Backend and prior browser evidence** | The current Edge run stopped at registration and did not reach extraction. The full backend suite covers CSV, XLSX, PDF, DOCX, TXT, malformed input, provenance, retries, and authorization. Prior M6 Edge evidence includes XLSX extraction. |
| C — Transformation | **Automated and prior browser evidence** | The current Edge replay did not reach a transformation. Registry/adapter and integration tests cover all eight declared pairs. The M6 closeout at this baseline records Edge discovery, representative transformations, XLSX/HTML downloads, and JSON integration output. |
| D — Search | **Automated evidence** | Project-scoped PostgreSQL full-text search and result references are covered by integration tests. The current Edge replay did not reach search. No semantic, vector, embedding, or other M9 functionality was added. |
| E — AI analysis | **Pass for mock/disabled modes** | The current Edge project page showed that `AI_PROVIDER=none` leaves deterministic features available. The PostgreSQL-backed mock-provider integration test now asserts persisted provider model and usage. Gemini credentials and paid endpoints were not exercised; no browser mock-provider submission was completed. |
| F — Lifecycle and deletion | **Automated and prior M6 evidence** | Source deletion, output revocation, ownership, and source integrity are covered by backend tests. The current Edge replay did not reach deletion; the M6 closeout at this baseline records source immutability and unauthorized output denial. |
| G — Worker recovery | **Pass for automated lease/retry/fencing paths; live fault injection limited** | Expired-lease recovery, retry safety, stale-generation fencing, worker failure, and exhausted attempts passed integration tests. A mid-operation kill-and-restart was not performed. |

## Security and data integrity

- Cross-user and cross-project resource isolation, role checks, API download authorization, and safe error contracts passed the backend integration suite.
- Prior M6 browser evidence records an unauthenticated output request denied with HTTP 401 and source checksum immutability. The current M0–M8 replay did not reach output download or deletion.
- CSV/XLSX checksum and source-integrity checks, deletion revocation, and output authorization are covered by integration tests. No tested transform modified the original asset.
- Prior M6 browser evidence includes inspection of an HTML download; JSON→HTML escaping and formula-injection/spreadsheet-cell safety are covered by adapter tests. Uploaded content is not executed.
- Parser limits, bounded file/archive/row/cell/output sizes, temporary-file lifetimes, source provenance, and safe failures are covered across unit and integration tests. No production service or paid provider was targeted.
- No SQL injection, path traversal, cross-tenant disclosure, secret leak, or unauthorized-output defect was reproduced in the audited paths. This is a bounded local audit, not a penetration test.

## Defects and remediation

### P2 — M6 file-activity links used the wrong status route — fixed

- **Affected component:** `apps/web/src/features/files/file-activity-page.tsx`, `apps/web/src/features/files/file-activity-page.test.tsx`.
- **Reproduction:** open a source file’s activity after CSV→XLSX, JSON→XLSX, XLSX→JSON, JSON→HTML, or CSV→HTML; select “View details.”
- **Expected:** route to the registered transformation status page using the transformation record ID.
- **Actual before fix:** the three-pair route map omitted these identifiers, so the component fell back to `/operations/{transformation_id}`. That route expects a processing-operation ID, not the transformation record ID.
- **Root cause:** file activity mapped only the initial three transformation identifiers.
- **Fix/regression:** map all five identifiers to the generic `/transformations/{id}` route and add a parameterized test for every pair. Against the old map, all five new cases failed with the wrong `/operations/{id}` URL; after the fix, all 10 file-activity tests passed.

### Informational — known incomplete roadmap acceptance

- M0’s missing CI and clean-checkout verification, and M2’s cleanup/reconciliation/repair and deployment-supervision gaps, are explicitly listed in `docs/ROADMAP.md`; they are not newly introduced regressions and were not relabeled complete.
- M7 deployment supervision, M8 live Gemini verification/global quota controls, M4 OCR, and M5/M6 deferred formats remain out of scope for this audit or explicitly deferred by their milestones.

### P3 — Alembic metadata emits a foreign-key cycle warning

- **Affected component:** existing relationship between `file_assets` and `processing_operations`.
- **Observed behavior:** `alembic check` exits successfully and reports no new operations, but SQLAlchemy warns that it cannot sort the mutually dependent foreign-key cycle and will ignore constraints involving those tables during sorting.
- **Assessment:** no schema drift was detected; the warning is a maintainability risk for future SQLAlchemy/Alembic versions, not a migration failure. No schema change was made during this audit.

### P3 — repository Ruff formatting is inconsistent

- `ruff check backend tests` passes. `ruff format --check backend tests` reports **36 files** needing formatting and **226 already formatted**. The audit did not apply a broad formatting sweep. The changed AI integration test itself passes the targeted Ruff format check.

### Informational — current Edge replay blocked by conflicting QA workers

- **Reproduction:** authenticate in Edge, create a QA project, upload a small CSV, and poll its registration. The upload API returns 202, then the registration reaches `needs_attention` with `last_error_code=staging_object_missing`.
- **Expected:** a ready registration worker using the same durable staging root as the API verifies the staged object and completes registration.
- **Actual:** several registration workers remained `ready` in the disposable database after repeated QA worker launches. The failed operation’s staging-key file existed under the API’s configured `ready` directory, and a direct `LocalDurableStaging.inspect()` using that root verified its size and SHA-256; the worker that claimed the operation nevertheless reported it missing.
- **Assessment:** this is an unresolved test-environment configuration/interference blocker, not a confirmed product-code defect. The exact claiming process/root could not be isolated safely among the already-running QA workers; the current full browser replay is therefore partial. Do not count this as a successful end-to-end M0–M8 browser run. Re-run with one registration worker and a single shared staging mount before production sign-off.

## Automated and operational verification

| Check | Result |
|---|---|
| Backend `pytest tests -q` | **991 passed, 15 skipped** in 74.00s against the fresh PostgreSQL 17 audit database and the disposable Redis service on its verified host port. Skips are Windows symbolic-link creation limitations in local storage/staging tests. |
| Earlier backend attempts | One run against the reused browser QA database had **990 passed, 1 failed, 15 skipped** because the global health snapshot included stale worker rows left by QA worker launches. A fresh-database run with an incorrect Redis port had **985 passed, 6 failed, 15 skipped** (all failures were 503 Redis-unavailable responses). Neither issue reproduced after using a clean database and the verified Redis port; the full suite then passed. |
| Frontend `npm run test -- --run` | **113 passed across 23 files.** |
| Targeted activity regression | **5 failures against old mapping; 10/10 passed after fix.** |
| Ruff lint | `ruff check backend tests` — **passed**. |
| Ruff formatting | `ruff format --check backend tests` — **36 require formatting; 226 formatted**. No repository-wide reformat applied. |
| Mypy | `mypy backend` — **153 source files, no issues**. |
| Frontend build / TypeScript | `npm run build` (`tsc -b && vite build`) — **passed**, 129 modules transformed. |
| OpenAPI/generated API parity | **Passed:** 45 paths, 56 operations, 81 schemas, 179 local references. |
| Fresh database migration | PostgreSQL **17.12** migrated from empty to Alembic head `c8d41e7f2a90`. `alembic current` reports `(head)`; `alembic check` reports **no new upgrade operations**, with the cycle warning above. |
| Health | Live response `alive`; readiness `ready`, with database, Redis, and storage all `available`. |
| `git diff --check` | Passed on the final staged diff before commit. |

## Performance, operations, and limitations

- Parser/resource boundaries are exercised by tests, but no load, memory/RSS, throughput, or latency benchmark was conducted. No quantitative production capacity claim is made.
- Worker process health and operational metrics are database-backed. A live worker consuming test operations demonstrated that integration tests must run without concurrently polling QA operations; the clean full-suite rerun passed with QA workers quiesced.
- Readiness verifies PostgreSQL, Redis, and storage. Deployment-level process supervision, alert delivery, monitoring export, and restart/recovery runbooks remain later operational work.
- The Windows environment cannot create symbolic links for 15 tests, so those local filesystem edge cases remain unverified here.
- Browser coverage did not include PDF/DOCX extraction, every transformation pair, a browser AI submission using the mock provider, or a mid-operation worker crash/restart. Corresponding automated unit/integration coverage passed, but those journeys are not represented as browser evidence.
- The M6 XLSX→JSON contract intentionally emits sparse coordinates and values as text to preserve exact stored values; adapter tests explicitly assert text preservation. Consumers should not assume Excel numeric cells become JSON numeric primitives.
- No M9 embeddings, vector database, semantic search, or hybrid retrieval were introduced. M10/M11 work was not started.

## Changed files

- `apps/web/src/features/files/file-activity-page.tsx` — register the five missing transformation status routes.
- `apps/web/src/features/files/file-activity-page.test.tsx` — cover all five newly registered activity links.
- `tests/integration/test_ai_analysis_integration.py` — assert persisted model and JSON usage metadata for the mock-provider operation.
- `docs/M8_AI_INTEGRATION_CLOSEOUT.md` and `docs/ROADMAP.md` — replace stale Alembic-drift and Ruff-format counts with current audit evidence; existing milestone statuses remain unchanged.
- `docs/M0_M8_COMPREHENSIVE_QA_AUDIT.md` — this report.

## Historical milestone and release-readiness verdict (superseded)

**PASS WITH LIMITATIONS.** No unresolved critical or high defects were found, and the essential local file, extraction, search, transformation, authorization, deletion, and deterministic-AI-disabled workflows were verified. The M6 activity-route defect is fixed with regression coverage.

M0 and M2 must remain **In Progress**, and M3/M4 closeout remains pending as the roadmap states. The recommendation to proceed to M9 has been superseded by the stabilization addendum below.

## Final stabilization addendum (2026-12-15)

**Current baseline:** `ec90834c5a31a5df2f6b299760f2150be6667701` (`origin/main` at stabilization start).
**Current verdict: M0–M8 NOT COMPLETE.** M9 was not started.

### Updated findings

- **M0:** Added `.github/workflows/ci.yml`, locked setup instructions, Node engine metadata, staging configuration, and full local verification. Clean `npm ci` remained blocked by locked native `lightningcss`/Rollup files in the existing Windows worktree; hosted CI and a new clone remain unverified. M0 stays In Progress.
- **M2:** Added `GET /files/{file_asset_id}/content` with existing reader authorization, available-state enforcement, pre-copy storage metadata checks, bounded size, SHA-256 verification before and after the private temporary copy, attachment/no-store/nosniff headers, and cleanup. Automated tests cover tampering, oversized content, unauthenticated/cross-workspace access, and denial after deletion. The existing operator orphan inventory/cleanup command was confirmed; it is not a scheduled service. M2 stays In Progress pending full controlled Edge lifecycle and worker-interruption acceptance.
- **Interrupted `staging_object_missing`:** the earlier failure was not reproduced in a fresh controlled browser replay, so its root cause remains unconfirmed and it is not declared fixed. The local QA database contained multiple prior browser/stabilization databases; further repeated browser runs were stopped rather than adding competing workers.
- **Alembic:** all 19 historical revisions applied to a fresh PostgreSQL 17 database through `c8d41e7f2a90`. `alembic check` reports no schema drift or cycle warning after `use_alter=True` was added to the existing named FK; no migration history was changed.
- **Ruff:** the 36-file formatting backlog was formatted; `ruff check` and `ruff format --check` pass across all 264 Python files with no exclusions.
- **Frontend dependency security:** the original npm lockfile had two critical, one high, and two moderate audit findings. React Router `7.18.7` and Vitest `5.1.2` were applied with a refreshed lockfile; `npm audit` now reports zero vulnerabilities and the frontend suite/build pass.
- **Rate-limit regression isolation:** the test-only source address now uses a much larger private IPv4 space after a stale Redis key caused a collision; assertions were preserved.

### Current verification

| Check | Current result |
|---|---|
| Backend | 1,000 passed, 15 Windows symlink skips, 0 failed (54.42s) on disposable PostgreSQL 17/Redis |
| Focused M2/AI/auth regressions | 27 passed in 5.36s |
| Frontend | 113 Vitest tests passed across 23 files |
| TypeScript / production build | Passed; 137 modules transformed |
| OpenAPI parity | Passed: 46 paths, 57 operations, 81 schemas, 180 local references |
| Mypy | Passed for 154 backend source files |
| Ruff | Lint and format passed across 264 files; no exclusions |
| Migration | Fresh upgrade through head; `alembic check` reports no new operations or FK-cycle warning |
| Browser | Partial Edge evidence only; full clean upload/extraction/transformation/search/AI/deletion/worker-recovery journey not completed |
| Live Gemini | Not run; no credential requested or supplied |
| Clean install / hosted CI | Pending; local Windows `npm ci` was blocked by the locked native file, and hosted CI has not run |

Edge did verify authentication, project creation, partial extraction/transformation/search/AI paths, and a 27-byte original-content response with matching SHA-256 and expected security headers. This does not satisfy the requested complete browser replay. The full acceptance matrix and remaining limitations are in `docs/M0_M8_FINAL_STABILIZATION_CLOSEOUT.md` and `docs/M2_FILE_MANAGEMENT_CLOSEOUT.md`.

**Final milestone decision:** M0, M2, and M3/M4 closeout are not fully accepted; do not begin M9 until clean-checkout setup and the remaining M2 browser/operational acceptance are complete.