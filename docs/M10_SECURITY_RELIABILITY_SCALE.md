# ForgeStruct M10 — Security, Reliability and Scale

**Status:** In progress — Linux PDF/Office/TXT parser and transformation containment, and persistent/staging logical quotas have CI evidence; CSV child isolation is implemented with Linux verification pending; broader M10 and production acceptance remain open

**Code-bearing baseline:** `main` at PR #31 merge commit `054e9bade5cb29c4951103e31452bb2b9d964af1`; PRs #28–#29 are documentation-only
**Database migration:** `b7e91f36c4ad` adds byte accounting to persistent storage write intents; it follows the prior schema head `f0b64a179c32`.

## Gap assessment

| Area | M9 baseline | M10 result |
|---|---|---|
| Authentication and tenant isolation | Signed/expiring JWTs, active-user checks, reusable workspace membership and role authorization, same 404 for absent and cross-tenant resources | Retained; regression suite passes. No authorization model rewrite was needed. |
| File and parser boundaries | Upload-file, format, archive, parser-work admission, output, and duration bounds; storage-key validation; immutable originals | Added an ASGI request-body limit, Linux kernel containment for PDF, DOCX, XLSX, TXT, CSV, and deterministic transformation children, plus project/aggregate persistent-storage and staging-reservation quota checks. CSV Linux enforcement awaits PR #33 CI. |
| Search and lifecycle | PostgreSQL full-text search with project predicates, bounded pages, tombstone exclusion, and extraction purge | Retained; the full database-backed regression suite passes. No separate search state was introduced. |
| Worker/database reliability | PostgreSQL-backed durable operations, idempotency, leases, fencing, retries, recovery, foreign keys, and uniqueness constraints | Retained; the only new schema data is persistent-object byte accounting for quota decisions. Redis remains execution/health infrastructure, not the source of truth. |
| Observability | Request IDs, allowlisted structured logs, sanitized API errors, separate liveness/readiness, authenticated aggregate metrics | Retained; no sensitive fields were added to responses or logs. |
| Request-body size | No pre-parser ASGI bound; endpoint file-size checks could occur after multipart spooling | Fixed with declared-length rejection and streamed-byte counting. |

No additional API rate limiter or monitoring service was introduced. PDF, DOCX, XLSX, TXT, CSV, and registered deterministic transformations use Linux Landlock, seccomp, and operating-system resource limits in killable child processes; TXT sandbox probes passed PR #31 main CI run `51802255526`, while CSV probes await PR #33 Linux CI. The persistent-object migration and PostgreSQL advisory reservations enforce logical project, aggregate-persistent, and aggregate-staging caps. None enforces physical host-volume or multipart/tmp-file usage. This does not claim complete application isolation or container-escape resistance.

## Security boundaries and configuration

### Authentication, authorization, and resource isolation

The API uses signed HS256 JWTs with issuer, issued-at, expiry, and access-token type validation, then re-reads the active user. Workspace memberships and roles are enforced server-side through shared dependencies; cross-workspace resource IDs are intentionally indistinguishable from missing resources. Current project-owned files, transformations, extractions, search results, and downloads use those authorization boundaries. The frontend is not an authorization boundary.

### Upload and parser safety

`RequestBodyLimitMiddleware` is installed in `backend/app/main.py` outside FastAPI request parsing. It rejects a declared body larger than the applicable cap without reading it, and counts streamed ASGI body chunks when `Content-Length` is absent. Ordinary requests use `API_MAX_REQUEST_BODY_BYTES` (default 1 MiB, maximum 16 MiB). The upload route receives `MAX_UPLOAD_SIZE_BYTES + API_MAX_REQUEST_BODY_BYTES`, which permits bounded multipart metadata while still bounding the complete request. The existing staging layer continues to enforce the actual uploaded-file size.

File formats are identified and validated by existing staging and parser layers. Storage keys are validated independently of uploaded filenames; DOCX/XLSX archive contents are bounded and parsed without filesystem extraction. PDF, DOCX, XLSX, TXT, and CSV parsers and registry-backed CSV/JSON/XLSX/HTML transformations run in separately spawned children with bounded input/output and wall time, CPU time, address space, output-file size, and file descriptors; concurrent admission is bounded at two children per process type. CSV extraction retains its byte, row, column, cell, output, and deadline limits inside the child. The transformation child receives only bounded request metadata and the payload in a private temporary directory, runs with a sanitized environment and that directory as its working directory, and may read only the pre-created request/payload files, write only the pre-created result file, and use a private scratch subdirectory for bounded transformation-library temporary files. On Linux, Landlock enforces those paths; seccomp denies network, process creation/signalling, namespace, mount, and selected kernel-interface syscalls, with `no_new_privs` enabled. Children receive a parent-death signal; cancellation, timeout, and service shutdown terminate and reap them before the temporary directory or admission slot is released. Parser results cross back as size-bounded JSON, not pickle; transformation output is read by the trusted parent only after child exit and is then checked against the final-output limit, validated, and hashed by the existing registry. Failure to establish the sandbox fails closed in staging/production. Non-Linux development runs do not provide these kernel controls. Original uploads are immutable; uploaded scripts and generated code are not executed by the application.

PDF, DOCX, XLSX, TXT, CSV, and transformation memory and CPU settings are documented in `.env.example`; these process types default to 512 MiB address space and 60 CPU seconds. TXT defaults to 20 MiB input/output, 100,000 lines, and 60 seconds wall time; CSV defaults to 100 MiB input, 20 MiB output, 100,000 rows, and 120 seconds wall time. Other parser and transformation wall-time defaults are format-specific. Transformations default to 128 MiB of process-transfer input and 20 MiB of final output; the per-file OS ceiling for intermediate scratch is bounded by the configured transfer ceiling. Configuration validates finite upper bounds for transfer bytes, final output bytes, memory, CPU time, and wall time. The checked-in example contains only local placeholders, not production secrets.

### Browser, API, and error handling

Existing React views render untrusted search and analysis content as text and use safe highlighting; access tokens are held in application memory rather than persistent browser storage. Existing CORS configuration and authenticated API boundaries are unchanged. API errors use the common sanitized response envelope; request-body rejections preserve the request ID. Application logs use approved-field allowlists and do not emit raw exception messages, stack traces, uploaded content, tokens, or arbitrary paths.

## Reliability, lifecycle, and scale

PostgreSQL remains authoritative for durable operations, file/extraction/transformation records, leases, retries, and state transitions. Worker claims and completion are idempotent and fenced; a duplicate or stale worker cannot publish an unfenced result. Redis/Celery are not used as the durable source of truth. Database constraints and transactional persistence protect referential integrity.

File deletion first makes the asset unavailable; project-scoped APIs and search exclude unavailable/tombstoned content. Purge removes derived extraction families. Existing integration tests cover retries, duplicate persistence, search exclusion, deletion, and purge behavior.

Search retains PostgreSQL full-text indexes, project scoping, result bounds, and a 5,000 maximum offset. File processing has format-specific byte, expanded-archive, element/row/cell, output, and execution-time bounds. No throughput or production-scale performance claim is made; this milestone did not run a load benchmark.

## Operational visibility

Liveness is process-only. Readiness separately performs bounded PostgreSQL, Redis, and local-storage checks. Authenticated metrics expose aggregate counts only. Request IDs and approved tenant/resource IDs are carried into structured logs, while sensitive values and raw exception details are excluded. API and processing-worker shutdown close parser and transformation admission, request child termination, and wait for reaping before service teardown.

## Regression and verification

The new request-boundary tests cover oversized declared bodies, streamed bodies without a length header, multipart rejection before endpoint parsing, request-ID/error behavior, and an upload within the configured allowance. Configuration tests cover the 1 MiB default and 16 MiB maximum.

Verification for the earlier PDF/request-boundary increment (historical):

| Check | Result |
|---|---|
| Backend full suite, disposable PostgreSQL and Redis | **PASS** — 1,015 passed, 15 skipped (Windows symbolic-link creation unavailable), 0 failed |
| Focused configuration/request-body tests | **PASS** — 73 passed |
| Ruff lint (`backend`, `tests`) | **PASS** — all checks passed |
| Ruff formatting (`backend`, `tests`) | **PASS** — 266 files already formatted |
| Mypy (`backend`) | **PASS** — no issues in 155 source files |
| Frontend tests | **PASS** — 115 passed in 23 files |
| TypeScript and production build | **PASS** — `npm run build` |
| OpenAPI type parity | **PASS** — 46 paths, 57 operations, 81 schemas, 180 local references |
| Application import | **PASS** — `backend.app.main` |
| Migration head and model consistency | **PASS** — `a9f11c72e6d4`; `alembic check` reports no new operations |
| Frontend dependency advisory scan | **PASS** — `npm audit --audit-level=low`, 0 vulnerabilities |
| Python dependency advisory scan | **PASS in recurring CI** — the current workflow runs checksum-verified OSV-Scanner against all locked packages; the result is point-in-time and not a future-vulnerability guarantee |
| Performance/load benchmark | **NOT RUN** — no representative production workload/environment was available; no performance claim is made |

### DOCX/XLSX increment — local Windows verification

| Check | Result |
|---|---|
| Backend unit suite | **PASS** — 943 passed, 19 skipped, 0 failed; 15 skips require Windows symlink privileges, and four Linux-only sandbox probes are intentionally skipped here |
| Ruff lint and formatting | **PASS** — all checks passed; 325 files already formatted |
| Mypy (`backend`) | **PASS** — no issues in 188 source files |
| Linux backend CI | **PASS** — run [51330563806](https://github.com/arifxlab/forgestruct/actions/runs/51330563806): 1,333 passed, 6 approved infrastructure skips, 0 failures/errors |
| Linux Landlock/seccomp probes | **PASS** — all four PDF/Office adversarial cases executed, with 0 skips, failures, or errors in `backend-test-reports` |

### Parser sandbox implementation evidence

The current M10 increments add `backend/app/services/parser_sandbox.py` and `backend/app/services/parser_process.py`. The shared Linux sandbox is applied inside PDF, DOCX, XLSX, TXT, and CSV parser children before they read untrusted documents and is reused by `backend/app/services/transformation_process.py`; no second sandbox implementation is introduced. Compose drops Linux capabilities and sets PID limits for the API and parser-running workers; the API memory ceiling and parser-service `/tmp` tmpfs bounds accommodate the bounded parser input/output budget. The API image installs the `libseccomp2` runtime.

Linux-only adversarial tests apply the same probes to PDF, Office, TXT, CSV, and transformation policies: access to an unapproved staged file, `/etc/passwd`, `/proc/self/environ`, network socket creation, process creation, bounded scratch-file creation, memory beyond the address-space limit, and sustained CPU work. Cancellation/timeout tests verify that parser and transformation children exit before their temporary inputs and admission slots are released. PR #11 backend CI run `51330563806` executed the PDF/Office adversarial probe cases without skips or failures. PR #12 backend CI run `51549153697` passed the full backend suite and skip-accountability gate with the transformation-specific Linux sandbox probes included. PR #31 main run `51802255526` passed the TXT cases; CSV sandbox probes await PR #33 Linux CI. This is per-process containment, not a separate user namespace/container or certification against kernel/container escapes.

DOCX/XLSX regression tests exercise existing valid and invalid document cases through the new child-process boundary. `tests/unit/test_transformation_process.py` exercises all eight registered conversion families (CSV/JSON/XLSX to JSON/CSV/XLSX/HTML), metadata/hash preservation, malformed-input and output-limit classification, transfer-size admission, concurrency saturation, timeout, cancellation, and shutdown. The local Windows run confirms functional behavior and lifecycle handling but cannot demonstrate Landlock/seccomp enforcement; the Linux backend CI job installs `libseccomp2` and is the source of kernel-policy evidence.

### Transformation-process isolation increment — PR #12

| Check | Result |
|---|---|
| Windows focused unit/lifecycle tests | **PASS** — 157 passed; six Linux-only sandbox probes skipped on Windows by platform guard |
| Ruff check and formatting | **PASS** — all checks passed; 327 files already formatted |
| Linux backend CI | **PASS** — run [51549153697](https://github.com/arifxlab/forgestruct/actions/runs/51549153697); Linux parser sandbox runtime installed, full backend test step and skip-accountability gate passed |
| Transformation sandbox enforcement | **PASS in Linux CI** — the filesystem/network/process/resource probe and CPU-bound probe ran as part of the backend suite; unexpected skips fail the accountability check |
| Dedicated Docker/broker and browser acceptance | **PASS** — six runtime tests and one authenticated browser journey passed in separate jobs |
| CI evidence retention | **PASS** — backend JUnit/coverage and runtime, browser, frontend, and dependency-security artifacts were retained through `2027-03-24T08:49:29Z` |
The paired push run `51549146078` also passed all six CI jobs. GitHub emitted non-blocking Node.js 20 deprecation warnings for Actions running on Node.js 24. Neither CI run validates a production host, aggregate disk quota, container-escape resistance, or representative capacity.

### TXT parser-process isolation — PR #31 Linux CI verification

`backend/app/services/txt_extraction.py` now supervises parsing in a bounded child-process pool, reuses `parser_process.py` and the shared Linux sandbox, returns validated size-bounded JSON, and terminates/reaps children on timeout, cancellation, or service shutdown before temporary input cleanup. Linux enforcement is mandatory in staging/production and the child receives finite address-space, CPU-time, wall-time, input, output, and line limits. CSV child isolation and its remaining Linux verification are detailed below.

| Check | Result |
|---|---|
| Windows backend unit suite | **PASS** — 1,001 passed, 25 skipped; 15 skips require Windows symlink privileges and 10 Linux-only sandbox probes are intentionally skipped here |
| TXT child-process behavior | **PASS locally** — success, timeout termination, cancellation, temporary-input cleanup, shutdown reaping/admission closure, encoding, and configured size/line limits |
| Ruff and mypy | **PASS** — full `backend`/`tests` lint and formatting checks; mypy reports no issues in 191 backend source files |
| Linux parser sandbox enforcement | **PASS in PR #31 main CI** — run `51802255526` passed the full Linux suite and skip-accountability gate with the TXT Landlock/seccomp and CPU probes enabled; CSV cases await PR #32 CI |
| PostgreSQL worker kill/restart recovery | **PASS in PR #31 main CI** — run `51802255526` passed the full backend suite, including the process-kill/lease-expiry/restart integration test; local DB connectivity was unavailable |

### CSV parser-process isolation — PR #33 Linux CI pending

`backend/app/services/csv_asset_extraction.py` copies each source into a private `CsvInputDirectory` and transfers cleanup ownership to `extract_csv_isolated`. The existing streaming/preflight parser runs in a two-child pool using `parser_process.py` and the shared Linux Landlock/seccomp policy. The child has finite input, rows, columns, cells, per-cell bytes, output, address-space, CPU-time, and wall-time limits; the parent validates the bounded JSON envelope and terminates/reaps the child before releasing temporary input and admission.

| Check | Result |
|---|---|
| CSV parser and asset unit coverage | **PASS locally** — process-boundary, valid/malformed/UTF-8, size and shape limits, timeout, cancellation, cleanup, worker shutdown, error classification, and child resource-status cases |
| Full Windows backend unit suite | **PASS** — 1,001 passed, 25 skipped; 10 Linux kernel sandbox probes are platform-skipped |
| Ruff and mypy | **PASS** — `ruff check backend tests`, `ruff format --check backend tests`, and `mypy backend` |
| Linux CSV sandbox probes | **PENDING PR #33 CI** — filesystem, network, process-creation, memory, output-size, and CPU probes must execute in the Linux backend job |
| PostgreSQL CSV worker integration | **PENDING PR #33 CI** — all 7 local tests errored during fixture setup because the configured PostgreSQL connection was refused (`WinError 1225`); no test body executed |

### Project-scoped persistent-storage quota increment — PR #13

`STORAGE_PROJECT_QUOTA_BYTES` configures a per-project durable-storage limit (10 GiB by default, bounded to 1 TiB). File registration, XLSX/CSV transformation publication, and reconstruction archive/manifest/output-package publication serialize admission on the project row and account for active assets plus outstanding persistent-write intents. The intent's byte reservation is retained across retries and failed writes, and is released from accounting only after physical purge is recorded. Legacy in-progress transformations and reconstruction stages with unknown intent size reserve their recomputed output bytes and recheck project capacity before publication. Existing persistent objects with unknown sizes fail closed until reconciled. For local storage, `scripts/storage_write_intent_inventory.py --reconcile-sizes` can recover sizes from matching regular files under their object gates; missing or non-regular objects remain unresolved and produce a nonzero result. Non-local unknown intents are reported but cannot be reconciled by this local-only command. Registration quota errors return HTTP 507 and log only the quota error class; processing workers record `PROJECT_STORAGE_QUOTA_EXCEEDED` as a permanent failure.

The per-project and total limits apply to logical, database-known persistent objects. They do not bound uploads before registration, temporary staging files, untracked/out-of-band objects, filesystem allocation, object-store versions, backups, replicas, or production host capacity. They are not physical-volume enforcement or a storage-capacity benchmark.

| Check | Result |
|---|---|
| PostgreSQL and ASGI registration/transformation integration | **PASS** — 20 tests, including authenticated upload, concurrent project/global/staging quota admission, unknown-size rejection, tombstone reservation, transformed-output accounting, and over-quota worker failure |
| Configuration unit tests | **PASS** — 85 tests, including the 10 GiB project, 1 TiB persistent-total, and 2 GiB staging defaults with bounded overrides |
| Ruff on changed Python files | **PASS** — all checks passed |
| Backend type checking | **PASS** — mypy reports no issues in 191 backend source files locally; PR #22 CI also passed full backend typing |
| Alembic state and model check | **PASS** — local head/check passed; PR #15 backend CI passed migration regression and `alembic check`; isolated downgrade testing remains unavailable locally due the loopback database guard |
| Full backend suite | **PASS in PR #22 CI** — run `51646714002`; local full collection was unavailable because the configured interpreter lacked `docker` and `requests` |
| Dedicated Docker/broker runtime acceptance | **PASS in PR #22 CI** — run `51646714002`; runtime JUnit reports 6 passed, 0 skipped, 0 failures, including reconstruction artifact accounting |

### Aggregate logical storage quota increment — PR #15

`STORAGE_TOTAL_QUOTA_BYTES` defaults to 1 TiB and is bounded to 1 PiB. Each persistent-object reservation first checks the existing per-project limit, then acquires a PostgreSQL transaction advisory lock and checks aggregate active asset sizes plus outstanding persistent-write reservations across projects. Registration, XLSX/CSV transformation, and reconstruction archive/manifest/package writers pass the configured limit; unknown persistent sizes fail closed until reconciled. The API returns HTTP 507 and records only the quota error class; workers mark quota exhaustion as permanent and unknown usage as retryable.

The focused local suite passed **117 tests**, including two simultaneous 6-byte registrations against separate projects and a 10-byte total quota; one succeeds and one is rejected. Ruff lint/format and targeted mypy also passed. PR/push CI runs [51589233550](https://github.com/arifxlab/forgestruct/actions/runs/51589233550) and [51589203126](https://github.com/arifxlab/forgestruct/actions/runs/51589203126) passed all six checks. The retained `validation-runtime-acceptance` JUnit reports **6 tests, 0 skipped, 0 failures, 0 errors**; `test_standalone_html_upload_reconstruct_validate_and_download_package` verifies all three reconstruction sizes and rejects a later upload with `GlobalStorageQuotaExceededError` after the aggregate limit is lowered.

Project and total persistent quotas count database-known permanent objects; the separate staging quota covers database-known incoming/ready reservations. None accounts for untracked/out-of-band files, multipart/tmp spooling, filesystem allocation/overhead, retained object-store versions, backups, replicas, or production host capacity. Operators must reconcile unknown objects and separately enforce physical-volume and backup limits.

### Aggregate staging reservation quota increment — PR #22

`STAGING_TOTAL_QUOTA_BYTES` defaults to 2 GiB and caps aggregate incoming/ready staging reservations across projects. The API reserves each request's configured per-file maximum before staging writes; incoming/ready hard-link pairs count once. Inspection reconciles both intents to the actual staged size before registration completes, and failed/abandoned objects retain their reservation until cleanup is confirmed. PostgreSQL advisory transaction locking serializes concurrent reservations; unknown staging sizes fail closed and can be reconciled by the read-only local inventory path when matching regular files exist.

The local isolated-database suite passed **147 tests** (one Docker-only backup/restore test skipped by its dedicated-job guard); it includes concurrent 6-byte reservations under a 10-byte staging cap. Ruff lint/format and targeted mypy passed. Main CI run `51646714002` passed the staging reservation regression and full backend suite.

This is a logical cap over database-known staged file bytes. It does not cap multipart parser spooling, OS temporary directories, inode overhead, filesystem allocation, or host volume usage; the existing request-body limits and Compose tmpfs/memory settings remain separate controls.

Backend commands (run with the test-only disposable PostgreSQL/Redis environment configured):

```powershell
uv run --offline --group dev pytest -q
uv run --offline --group dev ruff check backend tests
uv run --offline --group dev ruff format --check backend tests
uv run --offline --group dev mypy backend
uv run --offline --group dev alembic current
uv run --offline --group dev alembic heads
uv run --offline --group dev alembic check
```

Frontend commands, from `apps/web`:

```powershell
npm run test
npm run build
npm run check:api
npm audit --audit-level=low
```

PR #13 (`68d3af3a3bc01e27a131a92e114db233c1e3eb62`) adds migration `b7e91f36c4ad` after the prior `f0b64a179c32` head. It records known persistent-object sizes and preserves unknown legacy tombstone/orphan sizes as unknown; the inventory reconciler can repair local objects. The populated migration regression, full backend suite, and Linux runtime acceptance passed in main CI run `51582953168`. This is application-level project accounting, not aggregate-volume enforcement or production storage verification.

## Final security and architecture review

- **Cross-project access:** No issue found in reviewed routes; shared workspace authorization and regression tests remain in force.
- **Upload path escape:** No issue found; user filenames are not storage keys, and storage-key validation remains enforced.
- **Oversized request/multipart spooling:** Addressed by the new pre-parser body cap and tested for declared and streamed requests.
- **Parser/transformation resource exhaustion:** PDF, DOCX, XLSX, TXT, CSV parsing, and registered transformations have Linux-enforced address-space, CPU-time, output-file, descriptor, filesystem, network, process-creation, and wall-time bounds, with bounded per-type concurrency and service cgroup/PID ceilings. PR #31 CI verified TXT enforcement; CSV Linux enforcement awaits PR #33 CI. Temporary inputs/results are kept in private directories and are removed after the supervised child exits; finite aggregate host storage, representative capacity, and production Linux deployment enforcement are not established here.
- **Duplicate/failed worker or Redis outage:** PostgreSQL operations, leases, fencing, idempotency, and recovery remain authoritative; Redis is not the persistent state store. No new Redis-dependent correctness path was added.
- **Stale deletion/search data:** Existing availability predicates and purge behavior remain in place and are covered by the database-backed suite.
- **Sensitive response/log exposure:** No new sensitive values are returned or logged; body-limit errors use the common safe envelope.
- **Migration compatibility:** The quota-size migration is additive; local `alembic check` reports no drift, and main CI exercised the populated legacy backfill with active, tombstoned, and unknown orphan intents.
- **M0–M9 compatibility:** Focused tests and changed-file quality checks passed locally; full backend and migration checks passed in main CI run `51582953168`.

## Remaining risks

Severity reflects the current bounded local application design, not a production certification:

- **Critical: none identified.**
- **High: none identified.**
- **Medium:** The Linux sandbox covers PDF, DOCX, XLSX, TXT, CSV, and registered deterministic transformations, but does not provide a separate user namespace/container or container-escape certification; CSV Linux probes await PR #33 CI. Project, aggregate persistent, and staging logical quotas are implemented; aggregate physical staging/tmp-volume quotas, automated cleanup/reconciliation schedules, and malware scanning are not.
- **Low:** No global per-user/API rate limiter beyond existing authentication/admission controls; no representative performance/load benchmark.

These limitations do not weaken the existing deterministic processing, tenant isolation, or database-backed lifecycle guarantees. Linux CI has demonstrated the PDF, Office, TXT, and registered-transformation per-process kernel controls; CSV probes await PR #33 CI. Production-host behavior, aggregate staging/volume capacity, and deployment configuration remain unverified. Deployments processing hostile files at scale must maintain finite host and temporary-storage quotas and operational malware/retention policies before production exposure.