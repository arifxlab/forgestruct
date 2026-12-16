# ForgeStruct M10 — Security, Reliability and Scale

**Status:** Completed with documented limitations

**Baseline:** M9 at `5b8beb5e2fe965b66ff3293b035c0ea3b5a79a8a`
**Database migration:** None added; M9 head remains `a9f11c72e6d4`.

## Gap assessment

| Area | M9 baseline | M10 result |
|---|---|---|
| Authentication and tenant isolation | Signed/expiring JWTs, active-user checks, reusable workspace membership and role authorization, same 404 for absent and cross-tenant resources | Retained; regression suite passes. No authorization model rewrite was needed. |
| File and parser boundaries | Upload-file, format, archive, parser-work admission, output, and duration bounds; storage-key validation; immutable originals | Added an ASGI request-body limit before FastAPI JSON/multipart parsing. Existing per-file and parser limits remain authoritative. |
| Search and lifecycle | PostgreSQL full-text search with project predicates, bounded pages, tombstone exclusion, and extraction purge | Retained; the full database-backed regression suite passes. No separate search state was introduced. |
| Worker/database reliability | PostgreSQL-backed durable operations, idempotency, leases, fencing, retries, recovery, foreign keys, and uniqueness constraints | Retained; no schema change was needed. Redis remains execution/health infrastructure, not the source of truth. |
| Observability | Request IDs, allowlisted structured logs, sanitized API errors, separate liveness/readiness, authenticated aggregate metrics | Retained; no sensitive fields were added to responses or logs. |
| Request-body size | No pre-parser ASGI bound; endpoint file-size checks could occur after multipart spooling | Fixed with declared-length rejection and streamed-byte counting. |

No additional API rate limiter, parser sandbox, migration, or monitoring service was introduced: existing authentication/rate controls and bounded work admission already cover the current architecture, while those broader controls need deployment-level requirements and platform-specific design.

## Security boundaries and configuration

### Authentication, authorization, and resource isolation

The API uses signed HS256 JWTs with issuer, issued-at, expiry, and access-token type validation, then re-reads the active user. Workspace memberships and roles are enforced server-side through shared dependencies; cross-workspace resource IDs are intentionally indistinguishable from missing resources. Current project-owned files, transformations, extractions, search results, and downloads use those authorization boundaries. The frontend is not an authorization boundary.

### Upload and parser safety

`RequestBodyLimitMiddleware` is installed in `backend/app/main.py` outside FastAPI request parsing. It rejects a declared body larger than the applicable cap without reading it, and counts streamed ASGI body chunks when `Content-Length` is absent. Ordinary requests use `API_MAX_REQUEST_BODY_BYTES` (default 1 MiB, maximum 16 MiB). The upload route receives `MAX_UPLOAD_SIZE_BYTES + API_MAX_REQUEST_BODY_BYTES`, which permits bounded multipart metadata while still bounding the complete request. The existing staging layer continues to enforce the actual uploaded-file size.

File formats are identified and validated by existing staging and parser layers. Storage keys are validated independently of uploaded filenames; DOCX/XLSX archive contents are bounded and parsed without filesystem extraction. PDF uses a spawned child process with input, page, output, and wall-time bounds. DOCX/XLSX parser admission, package/output limits, and duration limits remain in place. Original uploads are immutable; uploaded scripts and generated code are not executed by the application.

The new setting is documented in `.env.example`. The checked-in example contains only a local placeholder, not a production secret.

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
| Python dependency advisory scan | **NOT VERIFIED** — no Python advisory scanner was configured in the project environment; no scanner was installed for this milestone |
| Performance/load benchmark | **NOT RUN** — no representative production workload/environment was available; no performance claim is made |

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
- **Parser resource exhaustion:** Input, package expansion, workload/output, and duration bounds are enforced. **Medium limitation:** Python parser work has no OS-enforced memory/CPU quota or sandbox; a running DOCX/XLSX thread cannot be forcibly stopped, and a timed-out PDF child may resist termination attempts.
- **Duplicate/failed worker or Redis outage:** PostgreSQL operations, leases, fencing, idempotency, and recovery remain authoritative; Redis is not the persistent state store. No new Redis-dependent correctness path was added.
- **Stale deletion/search data:** Existing availability predicates and purge behavior remain in place and are covered by the database-backed suite.
- **Sensitive response/log exposure:** No new sensitive values are returned or logged; body-limit errors use the common safe envelope.
- **Migration compatibility:** No migration was added; the M9 head and `alembic check` are clean.
- **M0–M9 compatibility:** Backend, frontend, OpenAPI, and migration regression checks pass.

## Remaining risks

Severity reflects the current bounded local application design, not a production certification:

- **Critical: none identified.**
- **High: none identified.**
- **Medium:** No hard OS memory/CPU sandbox for parsers; automated staging-retention/reconciliation and general storage quotas are not implemented; no malware scanning is provided.
- **Low:** No global per-user/API rate limiter beyond existing authentication/admission controls; no representative performance/load benchmark; Python dependency CVE scan not verified.

These limitations do not weaken the existing deterministic processing, tenant isolation, or database-backed lifecycle guarantees. Deployments processing hostile files at scale should add operating-system/container resource controls, storage quotas, and an operational malware/retention policy before production exposure.