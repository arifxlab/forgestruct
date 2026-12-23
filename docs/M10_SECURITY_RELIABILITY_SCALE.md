# ForgeStruct M10 — Security, Reliability and Scale

**Status:** In progress — Linux PDF, DOCX, and XLSX parser containment implemented; broader M10 acceptance remains open

**Baseline:** M9 at `5b8beb5e2fe965b66ff3293b035c0ea3b5a79a8a`
**Database migration:** None added; M9 head remains `a9f11c72e6d4`.

## Gap assessment

| Area | M9 baseline | M10 result |
|---|---|---|
| Authentication and tenant isolation | Signed/expiring JWTs, active-user checks, reusable workspace membership and role authorization, same 404 for absent and cross-tenant resources | Retained; regression suite passes. No authorization model rewrite was needed. |
| File and parser boundaries | Upload-file, format, archive, parser-work admission, output, and duration bounds; storage-key validation; immutable originals | Added an ASGI request-body limit before FastAPI parsing and Linux kernel containment for PDF, DOCX, and XLSX parser children. Transformation-process OS isolation remains open. |
| Search and lifecycle | PostgreSQL full-text search with project predicates, bounded pages, tombstone exclusion, and extraction purge | Retained; the full database-backed regression suite passes. No separate search state was introduced. |
| Worker/database reliability | PostgreSQL-backed durable operations, idempotency, leases, fencing, retries, recovery, foreign keys, and uniqueness constraints | Retained; no schema change was needed. Redis remains execution/health infrastructure, not the source of truth. |
| Observability | Request IDs, allowlisted structured logs, sanitized API errors, separate liveness/readiness, authenticated aggregate metrics | Retained; no sensitive fields were added to responses or logs. |
| Request-body size | No pre-parser ASGI bound; endpoint file-size checks could occur after multipart spooling | Fixed with declared-length rejection and streamed-byte counting. |

No additional API rate limiter, migration, or monitoring service was introduced. PDF, DOCX, and XLSX parsing use Linux Landlock, seccomp, and operating-system resource limits in killable child processes. Transformation processes and unrelated parsers remain outside this increment; this does not claim complete application isolation or container-escape resistance.

## Security boundaries and configuration

### Authentication, authorization, and resource isolation

The API uses signed HS256 JWTs with issuer, issued-at, expiry, and access-token type validation, then re-reads the active user. Workspace memberships and roles are enforced server-side through shared dependencies; cross-workspace resource IDs are intentionally indistinguishable from missing resources. Current project-owned files, transformations, extractions, search results, and downloads use those authorization boundaries. The frontend is not an authorization boundary.

### Upload and parser safety

`RequestBodyLimitMiddleware` is installed in `backend/app/main.py` outside FastAPI request parsing. It rejects a declared body larger than the applicable cap without reading it, and counts streamed ASGI body chunks when `Content-Length` is absent. Ordinary requests use `API_MAX_REQUEST_BODY_BYTES` (default 1 MiB, maximum 16 MiB). The upload route receives `MAX_UPLOAD_SIZE_BYTES + API_MAX_REQUEST_BODY_BYTES`, which permits bounded multipart metadata while still bounding the complete request. The existing staging layer continues to enforce the actual uploaded-file size.

File formats are identified and validated by existing staging and parser layers. Storage keys are validated independently of uploaded filenames; DOCX/XLSX archive contents are bounded and parsed without filesystem extraction. PDF, DOCX, and XLSX parsers run in separately spawned children with bounded input/output and wall time, CPU time, address space, output-file size, and file descriptors; concurrent admission remains bounded at two children per parser type. On Linux, Landlock restricts filesystem access to runtime files, the staged input, and one pre-created result file; seccomp denies network, process creation/signalling, namespace, mount, and selected kernel-interface syscalls, with `no_new_privs` enabled. Child results cross back to the service as size-bounded JSON, not pickle. Cancellation and shutdown terminate and reap the child before releasing its staged directory or parser slot. Failure to establish the sandbox fails the operation closed in staging/production. Non-Linux development/test runs do not provide these kernel controls. Original uploads are immutable; uploaded scripts and generated code are not executed by the application.

PDF, DOCX, and XLSX memory and CPU settings are documented in `.env.example`; Office-parser defaults are 512 MiB address space, 60 CPU seconds, and 120 wall-clock seconds per child. The checked-in example contains only local placeholders, not production secrets.

### Browser, API, and error handling

Existing React views render untrusted search and analysis content as text and use safe highlighting; access tokens are held in application memory rather than persistent browser storage. Existing CORS configuration and authenticated API boundaries are unchanged. API errors use the common sanitized response envelope; request-body rejections preserve the request ID. Application logs use approved-field allowlists and do not emit raw exception messages, stack traces, uploaded content, tokens, or arbitrary paths.

## Reliability, lifecycle, and scale

PostgreSQL remains authoritative for durable operations, file/extraction/transformation records, leases, retries, and state transitions. Worker claims and completion are idempotent and fenced; a duplicate or stale worker cannot publish an unfenced result. Redis/Celery are not used as the durable source of truth. Database constraints and transactional persistence protect referential integrity.

File deletion first makes the asset unavailable; project-scoped APIs and search exclude unavailable/tombstoned content. Purge removes derived extraction families. Existing integration tests cover retries, duplicate persistence, search exclusion, deletion, and purge behavior.

Search retains PostgreSQL full-text indexes, project scoping, result bounds, and a 5,000 maximum offset. File processing has format-specific byte, expanded-archive, element/row/cell, output, and execution-time bounds. No throughput or production-scale performance claim is made; this milestone did not run a load benchmark.

## Operational visibility

Liveness is process-only. Readiness separately performs bounded PostgreSQL, Redis, and local-storage checks. Authenticated metrics expose aggregate counts only. Request IDs and approved tenant/resource IDs are carried into structured logs, while sensitive values and raw exception details are excluded. Worker shutdown closes DOCX/XLSX parser admission, requests child termination, and waits for reaping before service teardown.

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

The current M10 increments add `backend/app/services/parser_sandbox.py` and `backend/app/services/parser_process.py`. The shared Linux sandbox is applied inside PDF, DOCX, and XLSX parser children before they read untrusted documents. Compose drops Linux capabilities and sets PID limits for the API and parser-running workers; the API memory ceiling and parser-service `/tmp` tmpfs bounds accommodate the bounded parser input/output budget. The API image installs the `libseccomp2` runtime.

Linux-only adversarial tests apply the same probes to PDF and Office parser policies: access to an unapproved staged file, `/etc/passwd`, `/proc/self/environ`, network socket creation, process creation, output beyond the file-size limit, memory beyond the address-space limit, and sustained CPU work. Cancellation/timeout tests verify that DOCX/XLSX children exit before their temporary input and admission slot are released. PR #11 backend CI run `51330563806` executed all four PDF/Office adversarial probe cases without skips or failures. This is per-process containment, not a separate user namespace/container or certification against kernel/container escapes.

DOCX/XLSX regression tests exercise existing valid and invalid document cases through the new child-process boundary. The local Windows run confirms the parser API and lifecycle behavior but cannot demonstrate Landlock/seccomp enforcement; the Linux backend CI job installs the `libseccomp2` runtime and supplies the kernel-policy evidence cited above.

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

There is no M10 schema migration to downgrade or re-upgrade. The existing M0–M9 schema was already at its single head; `alembic check` found no model drift.

## Final security and architecture review

- **Cross-project access:** No issue found in reviewed routes; shared workspace authorization and regression tests remain in force.
- **Upload path escape:** No issue found; user filenames are not storage keys, and storage-key validation remains enforced.
- **Oversized request/multipart spooling:** Addressed by the new pre-parser body cap and tested for declared and streamed requests.
- **Parser resource exhaustion:** PDF, DOCX, and XLSX parsing now have Linux-enforced address-space, CPU-time, output-file, descriptor, filesystem, network, process-creation, and wall-time bounds, with bounded per-type concurrency and service cgroup/PID ceilings. Transformation processes remain outside this sandbox; no representative aggregate-capacity or production Linux host verification is claimed.
- **Duplicate/failed worker or Redis outage:** PostgreSQL operations, leases, fencing, idempotency, and recovery remain authoritative; Redis is not the persistent state store. No new Redis-dependent correctness path was added.
- **Stale deletion/search data:** Existing availability predicates and purge behavior remain in place and are covered by the database-backed suite.
- **Sensitive response/log exposure:** No new sensitive values are returned or logged; body-limit errors use the common safe envelope.
- **Migration compatibility:** No migration was added; the M9 head and `alembic check` are clean.
- **M0–M9 compatibility:** Backend, frontend, OpenAPI, and migration regression checks pass.

## Remaining risks

Severity reflects the current bounded local application design, not a production certification:

- **Critical: none identified.**
- **High: none identified.**
- **Medium:** The Linux parser sandbox covers PDF, DOCX, and XLSX, but transformation processes remain outside it. Automated staging-retention/reconciliation and general storage quotas are not implemented, and no malware scanning is provided.
- **Low:** No global per-user/API rate limiter beyond existing authentication/admission controls; no representative performance/load benchmark.

These limitations do not weaken the existing deterministic processing, tenant isolation, or database-backed lifecycle guarantees. Linux CI has demonstrated the PDF and Office per-process kernel controls; production-host behavior, aggregate-capacity limits, and deployment configuration remain unverified. Deployments processing hostile files at scale must extend OS-level isolation to remaining parser/transformation processes and establish storage quotas plus operational malware/retention policies before production exposure.