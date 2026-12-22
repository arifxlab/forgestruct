# ForgeStruct M10 — Security, Reliability and Scale

**Status:** In progress — Linux PDF parser containment implemented; broader M10 acceptance remains open

**Baseline:** M9 at `5b8beb5e2fe965b66ff3293b035c0ea3b5a79a8a`
**Database migration:** None added; M9 head remains `a9f11c72e6d4`.

## Gap assessment

| Area | M9 baseline | M10 result |
|---|---|---|
| Authentication and tenant isolation | Signed/expiring JWTs, active-user checks, reusable workspace membership and role authorization, same 404 for absent and cross-tenant resources | Retained; regression suite passes. No authorization model rewrite was needed. |
| File and parser boundaries | Upload-file, format, archive, parser-work admission, output, and duration bounds; storage-key validation; immutable originals | Added an ASGI request-body limit before FastAPI parsing and Linux kernel containment for the PDF child. DOCX/XLSX and transformation-process OS isolation remain open. |
| Search and lifecycle | PostgreSQL full-text search with project predicates, bounded pages, tombstone exclusion, and extraction purge | Retained; the full database-backed regression suite passes. No separate search state was introduced. |
| Worker/database reliability | PostgreSQL-backed durable operations, idempotency, leases, fencing, retries, recovery, foreign keys, and uniqueness constraints | Retained; no schema change was needed. Redis remains execution/health infrastructure, not the source of truth. |
| Observability | Request IDs, allowlisted structured logs, sanitized API errors, separate liveness/readiness, authenticated aggregate metrics | Retained; no sensitive fields were added to responses or logs. |
| Request-body size | No pre-parser ASGI bound; endpoint file-size checks could occur after multipart spooling | Fixed with declared-length rejection and streamed-byte counting. |

No additional API rate limiter, migration, or monitoring service was introduced. The PDF parser now uses Linux Landlock, seccomp, and resource limits in its existing spawned child process. DOCX/XLSX parsing and transformation processes still require a separately implemented OS-isolation boundary; this increment does not claim complete parser isolation or container-escape resistance.

## Security boundaries and configuration

### Authentication, authorization, and resource isolation

The API uses signed HS256 JWTs with issuer, issued-at, expiry, and access-token type validation, then re-reads the active user. Workspace memberships and roles are enforced server-side through shared dependencies; cross-workspace resource IDs are intentionally indistinguishable from missing resources. Current project-owned files, transformations, extractions, search results, and downloads use those authorization boundaries. The frontend is not an authorization boundary.

### Upload and parser safety

`RequestBodyLimitMiddleware` is installed in `backend/app/main.py` outside FastAPI request parsing. It rejects a declared body larger than the applicable cap without reading it, and counts streamed ASGI body chunks when `Content-Length` is absent. Ordinary requests use `API_MAX_REQUEST_BODY_BYTES` (default 1 MiB, maximum 16 MiB). The upload route receives `MAX_UPLOAD_SIZE_BYTES + API_MAX_REQUEST_BODY_BYTES`, which permits bounded multipart metadata while still bounding the complete request. The existing staging layer continues to enforce the actual uploaded-file size.

File formats are identified and validated by existing staging and parser layers. Storage keys are validated independently of uploaded filenames; DOCX/XLSX archive contents are bounded and parsed without filesystem extraction. PDF parsing uses a spawned child process with input, page, output, wall-time, CPU-time, address-space, file-size, and descriptor limits. On Linux, Landlock restricts filesystem access to runtime files, the staged input, and one pre-created result file; seccomp denies network, process-creation, process-signalling, namespace, mount, and selected kernel-interface syscalls, with `no_new_privs` enabled. Failure to establish the Linux sandbox fails the PDF operation closed. Non-Linux development/test runs do not provide these kernel controls; staging/production PDF parsing fails closed when Linux is unavailable. DOCX/XLSX parser admission, package/output limits, and duration limits remain in place, but lack this OS sandbox. Original uploads are immutable; uploaded scripts and generated code are not executed by the application.

The PDF memory and CPU settings are documented in `.env.example`. The checked-in example contains only local placeholders, not production secrets.

### Browser, API, and error handling

Existing React views render untrusted search and analysis content as text and use safe highlighting; access tokens are held in application memory rather than persistent browser storage. Existing CORS configuration and authenticated API boundaries are unchanged. API errors use the common sanitized response envelope; request-body rejections preserve the request ID. Application logs use approved-field allowlists and do not emit raw exception messages, stack traces, uploaded content, tokens, or arbitrary paths.

## Reliability, lifecycle, and scale

PostgreSQL remains authoritative for durable operations, file/extraction/transformation records, leases, retries, and state transitions. Worker claims and completion are idempotent and fenced; a duplicate or stale worker cannot publish an unfenced result. Redis/Celery are not used as the durable source of truth. Database constraints and transactional persistence protect referential integrity.

File deletion first makes the asset unavailable; project-scoped APIs and search exclude unavailable/tombstoned content. Purge removes derived extraction families. Existing integration tests cover retries, duplicate persistence, search exclusion, deletion, and purge behavior.

Search retains PostgreSQL full-text indexes, project scoping, result bounds, and a 5,000 maximum offset. File processing has format-specific byte, expanded-archive, element/row/cell, output, and execution-time bounds. No throughput or production-scale performance claim is made; this milestone did not run a load benchmark.

## Operational visibility

Liveness is process-only. Readiness separately performs bounded PostgreSQL, Redis, and local-storage checks. Authenticated metrics expose aggregate counts only. Request IDs and approved tenant/resource IDs are carried into structured logs, while sensitive values and raw exception details are excluded. Existing startup/shutdown and worker recovery behavior was retained.

## Regression and verification

The new request-boundary tests cover oversized declared bodies, streamed bodies without a length header, multipart rejection before endpoint parsing, request-ID/error behavior, and an upload within the configured allowance. Configuration tests cover the 1 MiB default and 16 MiB maximum.

Verification on the isolated M10 worktree:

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

### PDF sandbox implementation evidence

The current M10 increment adds `backend/app/services/parser_sandbox.py`, applies it inside the existing PDF child before parsing, and caps PDF parser concurrency at two children. Compose now drops Linux capabilities and sets PID limits for the API and parser-running workers; the API memory ceiling and both parser-service `/tmp` tmpfs bounds were adjusted to accommodate the bounded concurrent PDF input/output budget. The API image installs the `libseccomp2` runtime.

Linux-only adversarial tests attempt access to an unapproved staged file, `/etc/passwd`, `/proc/self/environ`, network socket creation, process creation, output beyond the file-size limit, memory beyond the address-space limit, and sustained CPU work. They must execute on Linux; Windows skips are not evidence of kernel enforcement. CI on the isolated Linux runner is the required execution proof for this increment. This is a process sandbox for the PDF parser, not a separate user namespace/container and not a certification against kernel or container escapes.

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
- **Parser resource exhaustion:** PDF parsing now has Linux-enforced address-space, CPU-time, output-file, descriptor, filesystem, network, process-creation, and wall-time bounds, with two-child concurrency and service cgroup/PID ceilings. DOCX/XLSX and transformation processes still lack this per-process OS sandbox; no representative aggregate-capacity or production Linux host verification is claimed.
- **Duplicate/failed worker or Redis outage:** PostgreSQL operations, leases, fencing, idempotency, and recovery remain authoritative; Redis is not the persistent state store. No new Redis-dependent correctness path was added.
- **Stale deletion/search data:** Existing availability predicates and purge behavior remain in place and are covered by the database-backed suite.
- **Sensitive response/log exposure:** No new sensitive values are returned or logged; body-limit errors use the common safe envelope.
- **Migration compatibility:** No migration was added; the M9 head and `alembic check` are clean.
- **M0–M9 compatibility:** Backend, frontend, OpenAPI, and migration regression checks pass.

## Remaining risks

Severity reflects the current bounded local application design, not a production certification:

- **Critical: none identified.**
- **High: none identified.**
- **Medium:** The new Linux sandbox covers PDF only; DOCX/XLSX and transformation processes still need OS isolation. Automated staging-retention/reconciliation and general storage quotas are not implemented, and no malware scanning is provided.
- **Low:** No global per-user/API rate limiter beyond existing authentication/admission controls; no representative performance/load benchmark.

These limitations do not weaken the existing deterministic processing, tenant isolation, or database-backed lifecycle guarantees. The new PDF kernel controls still require Linux CI execution evidence and deployment verification. Deployments processing hostile files at scale must extend OS-level isolation to remaining parser/transformation processes and establish storage quotas plus operational malware/retention policies before production exposure.