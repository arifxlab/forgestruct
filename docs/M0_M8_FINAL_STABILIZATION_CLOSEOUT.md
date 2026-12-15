# M0–M8 Final Stabilization Closeout

**Verdict: M0–M8 NOT COMPLETE**<br>
**Baseline:** `ec90834c5a31a5df2f6b299760f2150be6667701` (`origin/main` at stabilization start)<br>
**Verification date:** 2026-12-15<br>
**M9:** Not started

This closeout records the actual fixes and verification performed in the isolated worktree. It supersedes the earlier M0–M8 audit status where the findings have been updated below; it does not treat unrun browser, clean-install, or live-worker checks as passed.

## Original findings and root causes

- **M0 setup/verification gaps:** the developer documentation lacked a locked clean-install acceptance result; CI was absent. A CI workflow and setup guidance were added, but local `npm ci` could not replace locked native `lightningcss`/Rollup files in the existing Windows worktree, and the hosted workflow has not yet run.
- **M2 partial status:** the durable upload/registration/list/delete/purge machinery and safe operator orphan-cleanup command already existed. The genuine API gap was authenticated retrieval of original file bytes; this has been implemented and regression-tested. Scheduled cleanup and process supervision remain deferred/incomplete.
- **Interrupted browser registration (`staging_object_missing`):** the prior run used competing/reused QA state. This stabilization did not complete a new controlled upload-to-delete replay, so the exact cause is still unconfirmed and is not declared fixed.
- **Alembic cycle/schema warning:** the named `file_assets.deletion_operation_id` foreign key formed a metadata dependency cycle. Setting `use_alter=True` on that existing named constraint removes the metadata cycle without changing migration history; fresh migration and schema checks now pass.
- **Ruff formatting backlog:** the 36-file backlog was formatting-only; formatting was applied without intended behavior changes and no backend files were excluded.
- **Frontend type errors:** React Router v7 no longer accepts the old v6 `future` props. They were removed from the application and current tracked UI tests, restoring TypeScript/production build.
- **Frontend dependency security:** the baseline npm lock audited with five findings (two critical `tinypool`, one high React Router, two moderate Vitest). React Router and Vitest were upgraded to their fixed supported versions, the lockfile was refreshed, and the current `npm audit` is clean; frontend tests/build pass on the new versions.
- **Login rate-limit test collision:** the integration test reused a small documentation IP range, allowing stale Redis keys to affect later runs. It now generates a test-only address from a much larger private IPv4 space; rate-limit assertions were not weakened.

## M0–M8 acceptance matrix

| Milestone | Status | Stabilization assessment |
|---|---|---|
| M0 — Engineering foundation | **Partial** | Version/lock guidance, staging configuration, CI, format/type/test/build/API gates are in place and pass locally. Clean-checkout install is unverified because `npm ci` was blocked by the locked native file; hosted CI is pending. |
| M1 — Backend foundation | Complete | Full backend suite and fresh PostgreSQL migration pass; no API contract regression was found. |
| M2 — File management | **Partial** | Original-content retrieval was implemented with integrity, authorization, deletion revocation, and tests. Full controlled browser lifecycle and live worker interruption remain unverified; scheduled reconciliation is not implemented. See `docs/M2_FILE_MANAGEMENT_CLOSEOUT.md`. |
| M3 — File intelligence/format detection | Implemented; closeout pending | Backend suite passes; a complete new browser format-intake replay was not completed. |
| M4 — PDF intelligence | Implemented; closeout pending | Backend extraction/search coverage passes; complete controlled Edge extraction journey remains unverified. OCR remains intentionally deferred. |
| M5 — Document processing/extraction | Complete | Full backend/frontend verification passes; historical cycle/drift findings are resolved as below. |
| M6 — Transformation engine | Complete | Existing eight-pair contract remains intact; frontend/API parity and backend suite pass. Browser journey was partial, not repeated in full. |
| M7 — Asynchronous processing | Complete | Lease/fencing/retry tests pass. A deliberate live worker stop/restart was not performed. |
| M8 — AI integration | Complete with external limitation | Deterministic mock and AI-disabled/missing-credential paths are covered internally; live Gemini was not attempted because no credential was available. |

## M0 stabilization

- Documented Python 3.12.x (repository pin 3.12.14), Node.js 22.12+/22.x or 24.x, `uv sync --locked`, `npm ci`, staging path configuration, startup, health, worker, and frontend proxy instructions.
- Added `.github/workflows/ci.yml` for Python lock/lint/format/mypy/migrations/tests and Node 22.12/24 frontend tests/build/OpenAPI parity. The orphan-cleanup integration test receives its own newly created and migrated disposable database.
- Added Node `engines` metadata (`^22.12.0 || ^24.0.0`) and refreshed the npm lockfile with patched React Router `7.18.7` and Vitest `5.1.2`; added `STAGING_LOCAL_PATH` to `.env.example`.
- Docker Compose configuration was validated and provisions PostgreSQL/Redis only; no application Dockerfile exists. Local API, workers, and Vite startup remain documented as separate processes rather than adding an unrequested container image.
- Local checks passed after a lock-respecting package install restored the frontend packages. Clean `npm ci` did not complete in the existing Windows worktree: Windows refused replacement of locked native `lightningcss`/Rollup files. No process was force-killed to bypass the lock. A new clone/hosted CI run is still required before M0 can close.

## M2 stabilization

- Added `GET /files/{file_asset_id}/content` without changing storage architecture or migration history.
- The endpoint authorizes a file reader, requires an available asset, inspects size/SHA-256 under the existing object gate before allocating a private temporary copy, enforces the configured limit, verifies the copied bytes again, returns an attachment with `private, no-store` and `nosniff`, and removes the temporary copy after delivery.
- Automated coverage checks content bytes/headers, digest/size/limit rejection, unauthorized access, cross-workspace hiding, and denial after deletion. Source data remains immutable under the existing extraction/transformation/AI mechanisms.
- The existing `scripts/storage_write_intent_inventory.py` was confirmed as a conservative local operator tool: inventory first; explicit `--record-orphans`; dry-run `--cleanup-orphans`; and separately approved `--apply-cleanup` after age/reference/gate rechecks. It is not an automatic scheduler and does not support non-local backends.
- M2 remains partial until the complete controlled Edge lifecycle and worker interruption/recovery are verified and the scheduled cleanup/supervision requirements are dispositioned.

## Alembic and database verification

- Applied all 20 historical revisions through `c8d41e7f2a90` on a fresh disposable PostgreSQL database.
- `alembic check` reported no new upgrade operations; current metadata matches the migrated schema, including `deleted_at` timezone type.
- The FK-cycle warning was resolved by setting `use_alter=True` and the existing explicit constraint name on `file_assets.deletion_operation_id`, matching the existing migration. No migration file was edited, reordered, squashed, or rewritten.
- The full backend suite ran against disposable PostgreSQL/Redis. The separate orphan-cleanup database uses transaction rollback and isolated storage fixtures.

## Ruff, static analysis, and tests

- Ruff: `ruff check backend tests` passed; `ruff format --check backend tests` passed for all 264 Python files. The reported 36-file formatting backlog was applied; no files were intentionally excluded.
- Mypy: passed for 154 backend source files.
- Backend: 1,000 passed, 15 skipped, 0 failed. All 15 skips are Windows symbolic-link capability checks; no test was disabled or weakened.
- Frontend: 113 Vitest tests passed across 23 files.
- TypeScript and production build: passed; Vite transformed 137 modules.
- OpenAPI export/parity: passed with 46 paths, 57 operations, 81 schemas, and 180 local references.
- npm audit: 0 vulnerabilities.
- `git diff --check`: passed on the completed stabilization diff; rerun after final commit preparation.

## Edge browser replay

Microsoft Edge was used for a partial local replay. Observed: authentication, project creation, file/project screens, CSV extraction status, transformation status/output routes for CSV/JSON/XLSX/HTML, PostgreSQL full-text search returning an existing result, deterministic mock AI with structured evidence, and original-content retrieval (HTTP 200, 27 bytes, matching SHA-256, expected security headers). The backend health/readiness endpoints were 200 in the local environment.

Not completed in one clean isolated browser project: fresh supported-file uploads and format detection, the complete PDF extraction/provenance journey, representative correctness inspection for every CSV/JSON/XLSX/HTML result, source deletion/revocation in the UI, AI-disabled and missing-Gemini browser paths, and an intentional worker interruption/restart with fencing verification. The earlier `staging_object_missing` cause therefore remains unconfirmed. Browser evidence is partial, not a pass for the requested full journey.

## Performance and operational observations

- The one observed original-content response was a 27-byte fixture; it is a functional integrity check, not a representative large-file benchmark.
- Full-suite runtime is local validation, not a production-scale performance claim. No destructive load test, large-document memory study, or production workload was run.
- Retry, lease/fencing, storage cleanup, and operation polling behavior are exercised by automated tests. No controlled live storage failure, Redis outage/recovery, or worker-kill test was performed during this stabilization.
- Local orphan inventory/cleanup remains operator-run. Process supervision, scheduled cleanup, and hard parser CPU/RSS sandboxing remain deployment/roadmap work.

## Files changed

- Backend: added `backend/app/api/file_content.py`; registered the route in `backend/app/main.py`; hardened the existing deletion-operation FK metadata; added development/testing-only mock-provider selection and staging configuration.
- Tests: added file-content integrity/lifecycle coverage and updated auth, AI, and rate-limit test isolation; applied Ruff formatting to the reported backend/test backlog.
- Frontend: updated `apps/web/package.json` and `package-lock.json` for patched React Router/Vitest, regenerated `apps/web/src/api/generated/schema.d.ts`, and removed obsolete React Router v7 flags.
- Engineering/docs: added `.github/workflows/ci.yml`, updated `.env.example`, README, roadmap, architecture/data-flow/operations, prior milestone closeouts, the comprehensive audit, and the M2/final stabilization closeouts.

## Remaining limitations and verdict

- M0 clean-checkout installation and hosted CI execution remain pending.
- M2 full Edge lifecycle and worker-interruption acceptance remain pending; scheduled cleanup remains a roadmap gap.
- M3/M4 roadmap closeout labels remain pending even though their automated implementation tests pass.
- Live Gemini verification was not performed; no credential was requested or supplied. This does not block the deterministic mock or AI-disabled M8 paths.
- The full Edge journey is incomplete, so the acceptance rule for “M0–M8 COMPLETE WITH EXTERNAL LIMITATIONS” is not met.

**Final verdict: M0–M8 NOT COMPLETE.** Do not begin M9 until M0 clean setup and M2 browser/operational acceptance are completed and the remaining M3/M4 closeout labels are resolved.