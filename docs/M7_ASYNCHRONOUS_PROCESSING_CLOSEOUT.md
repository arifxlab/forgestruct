# M7 Asynchronous Processing Closeout

> This is the record of the earlier M7 reliability work. [`M7_EXIT_CRITERIA.md`](M7_EXIT_CRITERIA.md) holds the current criteria. Since then, the metrics also cover unfinished operations older than 30 days, retries and recoveries are audited, and alert rules exist.

M7 strengthens the existing PostgreSQL-backed registration and processing workers without adding a task broker or service boundary. PostgreSQL remains the source of truth for operation status, attempt history, retry schedules, leases, fencing generations, and worker-process liveness.

## Implemented

- Both worker entrypoints register `starting`, `ready`, `stopping`, and `stopped` states and refresh database-clock heartbeats. Shutdown stops further polling, allows the current `run_once()` call to return safely, disposes worker resources, and records the final state. Recoverable iteration and heartbeat failures are logged with safe event/error codes rather than terminating the polling service.
- The `worker_processes` registry reports registration and processing workers independently, uses a 10-second heartbeat and 45-second stale threshold by default, keeps recent worker diagnostics bounded to 50 records, and prunes records older than 30 days on worker startup. It is not used to authorize operation completion.
- Expired processing leases reclaimed by a worker increment the fencing generation and record recovery count/time. If the configured attempt limit is already exhausted, the operation transitions to `needs_attention`, clears its lease, records a finished attempt and `PROCESSING_ATTEMPTS_EXHAUSTED`, and cannot be reclaimed under the old generation.
- Operator dashboard and metrics expose worker counts by type, stale heartbeats, active operation counts, due retry backlog, oldest due retry, operation status counts, and safe recent failure details. Operator inspection, failed-operation retry, and expired-lease recovery remain guarded by the platform-operator capability and revalidate eligibility under PostgreSQL row locks.
- Storage publication and cleanup continue to use existing lease fencing and M2 write-intent cleanup. Lease recovery does not delete potential output objects, mutate original assets, or bypass the fenced publication path.

## Configuration and runtime

Apply Alembic migrations before starting the API or either worker. The new additive migration is `7a34d9c2e501` (`worker_processes`); it does not modify existing operation rows or storage objects. Start the registration and processing workers as separate processes using the commands in `docs/OPERATIONS.md`.

`WORKER_HEARTBEAT_INTERVAL_SECONDS` defaults to `10`; `WORKER_STALE_AFTER_SECONDS` defaults to `45` and must be at least twice the heartbeat interval. Processing poll, lease, maximum-attempt, and bounded retry backoff settings remain configurable through the existing `PROCESSING_WORKER_*` and `PROCESSING_RETRY_*` settings. Redis remains optional coordination infrastructure and is not authoritative for worker or operation state.

## Recovery and visibility

The platform-operator routes are `GET /platform/processing-operations/dashboard`, `GET /platform/processing-operations`, `GET /platform/processing-operations/{operation_id}`, `POST /platform/processing-operations/{operation_id}/retry`, and `POST /platform/processing-operations/{operation_id}/recover`. Retry applies only to eligible failed processing operations below the configured attempt limit. Recovery applies only to an expired processing lease, advances the generation, and schedules a bounded retry or moves exhausted work to `needs_attention`. Normal workspace operation-status access remains tenant-scoped.

`GET /health/metrics` requires platform-operator authorization and now includes `worker_processes`. Existing metric aggregates remain a 30-day indexed window; the worker list is limited to 50 most recently updated records. Application JSON logs report safe worker identity, operation identity, lifecycle event, outcome, and fixed error codes without raw exception messages or document content.

## Verification

- Backend: `uv run pytest -q` — **940 passed, 15 skipped** in 56.28 seconds. The skips are Windows symlink-creation limitations; the suite includes PostgreSQL claim concurrency, stale-owner fencing, retry exhaustion, registration metadata recovery, storage-intent cleanup, operator authorization, and `needs_attention` retry refusal.
- Schema: `uv run alembic upgrade head` succeeded from an empty disposable PostgreSQL 17 database through revision `7a34d9c2e501`; the migration adds worker liveness and registration recovery metadata.
- Worker lifecycle: all **4** PostgreSQL registry/entrypoint integration tests passed against the migrated database, covering both actual worker entrypoints, heartbeat/stale reporting, and graceful signal shutdown.
- Frontend: `npm --prefix apps/web test` — **99 passed across 21 files**; `npm --prefix apps/web run build` succeeded; `npm --prefix apps/web run check:api` confirmed generated types match all 38 paths and 48 operations.
- Static checks: `uv run ruff check backend tests`, `uv run ruff format --check` for changed Python files, and `uv run mypy backend/app` passed.
- Runtime: a locally launched Uvicorn API returned `200 {"status":"alive"}` from `/health/live` and `200` from `/health/ready` with PostgreSQL, Redis, and local storage all available. Verification used disposable PostgreSQL 17/Redis 8 containers and temporary storage; the existing development containers/database were not modified.
- Browser journey was not run; dashboard behavior was verified with Vitest and a production build.

## M0–M8 stabilization revalidation (2026-12-15)

- Backend: 1,000 passed, 15 Windows symbolic-link skips, 0 failed on disposable PostgreSQL 17/Redis; stale-lease fencing, retries, and operator APIs remain covered by the suite.
- Frontend: 113 Vitest tests passed across 23 files; TypeScript, production build, and OpenAPI parity passed.
- Ruff lint/format passed across all 264 Python files; mypy passed for 154 backend source files.
- Fresh migrations through `c8d41e7f2a90` and `alembic check` passed without schema drift or the previous FK-cycle warning.
- Edge exercised login, project/file routes, operations, and mock AI, but the complete controlled journey and live worker interruption/restart were not performed. This is not a browser-based M7 recovery acceptance.
- The hosted GitHub Actions workflow was added but has not yet run on GitHub.

## Known limitations

- Process supervision, automatic process restart, alert delivery, and Prometheus-compatible time-series export are deployment concerns and are not introduced by M7.
- Worker heartbeats are diagnostic and do not prove useful progress; a stale worker may require operator investigation. Operation leases and fencing remain the final ownership control.
- `needs_attention` records are visible to platform operators but are intentionally not reset or retried through the ordinary retry API; an operator must investigate the failure and use a reviewed reconciliation procedure rather than bypassing attempt history or publication fencing.
- Shutdown waits for the current operation and existing bounded PDF parser drain; Python threads or persistent child processes may outlive application-level timeouts as documented in `docs/OPERATIONS.md`.
- The new worker-process table contains diagnostic history only; its downgrade removes that history but not durable operations or storage data.