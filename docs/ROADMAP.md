# ForgeStruct — Product Roadmap

**Document Version:** 0.8
**Project:** ForgeStruct
**Last Updated:** 2026-12-29

## 1. Product Vision

ForgeStruct is a backend platform for understanding, processing, transforming, and managing digital files through a consistent, extensible architecture.

The platform aims to support multiple file categories through reusable infrastructure and format-specific processing capabilities.

The initial development strategy is to deliver complete, working vertical slices rather than building a large generic framework before real functionality exists.

## 2. Engineering Principles

1. Build working capabilities incrementally.
2. Keep the core deterministic and independent of AI services.
3. Treat uploaded files as untrusted input.
4. Preserve original files as immutable inputs.
5. Separate file registration from content processing.
6. Use explicit service and API contracts.
7. Persist durable application state in PostgreSQL.
8. Keep storage access behind an abstraction.
9. Test actual workflows and failure conditions.
10. Avoid premature microservices and unnecessary infrastructure.

## 3. Technology Direction

| Area | Technology |
|---|---|
| Backend language | Python 3.12 |
| API framework | FastAPI |
| Validation | Pydantic |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Cache and infrastructure | Redis |
| PDF extraction | pypdf |
| DOCX extraction | python-docx |
| XLSX extraction | openpyxl with bounded OOXML validation/streaming |
| Storage | Local filesystem abstraction |
| Dependency management | uv |
| Containerization | Docker |
| Testing | Pytest |
| Linting | Ruff |
| Type checking | mypy |

## 4. Milestone Overview

ForgeStruct's original acceptance scope is milestones M0–M12. Do not begin M13 until every original M0–M12 requirement is accepted with appropriate evidence.

| Milestone | Name | Current status |
|---|---|---|
| M0 | Engineering Foundation | PASS |
| M1 | Backend Foundation | PASS |
| M2 | File Management Foundation | PASS |
| M3 | File Intelligence and Format Detection | PASS |
| M4 | PDF Intelligence | PASS |
| M5 | Document Processing and Extraction | PASS |
| M6 | Transformation Engine | PASS |
| M7 | Asynchronous Processing Infrastructure | PARTIAL |
| M8 | AI Intelligence Integration | PASS |
| M9 | Search and Retrieval | PASS |
| M10 | Security, Reliability and Scale | PARTIAL |
| M11 | Production Readiness and Release | PARTIAL |
| M12 | Reconstruction and Modernization | PARTIAL |

Milestones describe product capabilities. Sprint numbers describe implementation increments within those milestones; they are not interchangeable.

## 5. M0 — Engineering Foundation

**Status: PASS — see the M0–M12 acceptance matrix**

### Objectives

Establish a reproducible development environment and maintainable repository.

### Delivered

- Repository and initial project structure.
- Python project and dependency management.
- Development environment configuration.
- Initial engineering documentation.
- Docker-based infrastructure foundation.
- Linting, testing, and static type-checking tools.
- Locked dependency installation instructions and `.env.example` storage/staging paths.
- GitHub Actions CI for backend lint/format/mypy/migrations/tests and frontend tests/build/OpenAPI checks.
- Clean-checkout setup verified in CI on fresh Linux and Windows machines, with a test that keeps the README and the CI jobs the same.

## 6. M1 — Backend Foundation

**Status: Completed**

### Objectives

Establish the core backend architecture and persistence foundation.

### Delivered

- FastAPI application foundation.
- Application configuration.
- PostgreSQL integration.
- SQLAlchemy asynchronous database access.
- Alembic migration infrastructure.
- Health endpoints.
- Structured backend module organization.
- Initial automated test infrastructure.

[`M1_EXIT_CRITERIA.md`](M1_EXIT_CRITERIA.md) defines the measurable exit criteria and their evidence.

## 7. M2 — File Management Foundation

**Status: PASS — accepted on 2026-12-29 at `772579e`**

### Objectives

Build reliable file acquisition, staging, registration, and permanent storage lifecycle management.

### Delivered implementation

#### Storage Foundation

- Storage backend protocol.
- Local filesystem storage implementation.
- Safe storage key handling.
- Object publication and inspection.
- Non-destructive storage operations.
- Storage copy operation for local processing.

#### File Acquisition and Registration

- File staging workflows.
- Multipart file upload API.
- Durable registration operations.
- File asset persistence.
- File integrity verification using SHA-256.
- Registration state management.
- Idempotency support.
- Worker claim and lease lifecycle.
- Fenced worker mutations.
- Retry and recovery foundations.
- Atomic registration completion.
- Registration status API.
- File asset retrieval API.
- Authenticated original-content retrieval with available-state enforcement, SHA-256/size verification, and post-deletion access revocation.
- Safe local orphan inventory and explicit dry-run/apply cleanup through the existing storage-write-intent mechanism.
- Scheduled local storage reconciliation with recorded findings for missing files and failed deletions, and age-gated orphan cleanup.
- Quotas enforced at admission only, so that accepted registrations always complete.
- Audited retry and discard of stopped registrations for project members and operators.
- Automatic deletion of interrupted uploads and discarded content.
- Format identification and classification from content for every registered file.
- Malware scanning before publication, with quarantine and an inspection command for older files.
- Multi-file and folder uploads with relative paths and an outcome for every file.
- Web pages for uploads, batches, recovery, quarantine, and original downloads.
- Configurable logical per-project and aggregate persistent-storage quotas with PostgreSQL serialization for total-capacity reservations.
- Separate registration worker process.

### Exit criteria and remaining work

[`M2_EXIT_CRITERIA.md`](M2_EXIT_CRITERIA.md) defines the measurable exit criteria, their tests, and evidence. PRs #69 and #70 delivered the last changes, and main run [52515839783](https://github.com/arifxlab/forgestruct/actions/runs/52515839783) passed all nine jobs.

These items are outside M2: additional storage backends, automatic repair of missing files, rescanning after signature updates, resumable uploads, and production supervision and alert delivery (M11).

## 8. M3 — File Intelligence and Format Detection

**Status: PASS — accepted on 2026-12-29**

[PR #71](https://github.com/arifxlab/forgestruct/pull/71) delivered it with final head `2983ea98fb9ced1c05bbcb7d53b618fdb635746c` and was merged as `939621985a30e7494ec94da2ae405f2bb8a0a437`. All nine CI jobs passed on the merge commit in main run [52568827809](https://github.com/arifxlab/forgestruct/actions/runs/52568827809). Junie reviewed the change independently, and the project owner accepted the milestone on 2026-12-29.

This is the only current definition of M3. The first roadmap used the number for an "Intelligence Engine Foundation", which was replaced on 2026-12-03. [`M3_EXIT_CRITERIA.md`](M3_EXIT_CRITERIA.md#earlier-definitions) keeps that history.

### Objectives

Determine file formats from actual content rather than trusting filenames or declared MIME types.

### Delivered

- Content-based file format detection.
- Signature-based identification.
- PDF detection, also behind leading junk, but not for a PDF inside another file.
- ZIP detection.
- PNG detection.
- JPEG detection.
- GIF detection.
- Unknown-format handling.
- A safe answer for damaged and hostile files.
- Unit, fuzz, and integration coverage for supported detection behavior.

M5 added DOCX, XLSX, and text to the detector. M2 added the wider classification that is stored for every registered file.

### Boundaries

Format recognition does not imply that every recognized format has a complete extraction implementation.

[`M3_EXIT_CRITERIA.md`](M3_EXIT_CRITERIA.md) defines the measurable exit criteria, their tests, and the known limits.

## 9. M4 — PDF Intelligence

**Status: PASS — PDF extraction lifecycle has CI evidence; OCR/image extraction remain deferred**

### Objectives

Deliver the first complete format-specific intelligence capability.

### Delivered

#### PDF Extraction

- PDF validation and content detection.
- PDF metadata extraction.
- Page count extraction.
- Per-page text extraction.
- Normalized extraction result contracts.
- Asynchronous wrapper around synchronous PDF extraction.

#### Asset Integration

- Processing of registered `AVAILABLE` file assets.
- Storage backend resolution using the asset's recorded backend.
- Storage abstraction-based copying into temporary local processing space.
- Temporary file cleanup.
- Preservation of original stored files.

#### Persistence

- PDF extraction database model.
- Per-page extraction database model.
- Unique extraction per file asset.
- Page ordering and uniqueness constraints.
- Foreign-key relationships and cascading deletion.
- Alembic migration.

#### API

- `POST /files/{file_asset_id}/pdf-extraction`
- `GET /files/{file_asset_id}/pdf-extraction`
- Structured extraction response.
- Persisted extraction retrieval, including per-page text.
- Explicit HTTP error mapping.
- Duplicate extraction conflict handling.

#### Verification

- Unit tests for extraction.
- Storage copy tests.
- Asset orchestration tests.
- Persistence tests.
- API tests.
- Integration coverage for PDF extraction and persistence.
- Integration coverage for the upload-to-registration-to-extraction lifecycle.

### Current limitations

- OCR is not implemented.
- Scanned PDF recognition is not implemented.
- Image extraction is not implemented.
- Embedding generation is not implemented.
- M4 PDF results did not include extractor-version metadata; M5 adds shared versioned provenance to extraction results.
- Duplicate extraction is rejected rather than automatically replaced.

### Delivery principle

Build complete, testable format-specific vertical slices before expanding into generic document-processing infrastructure.

## 10. M5 — Document Processing and Extraction

**Status: Complete — Sprint 21 closeout; DOCX and XLSX vertical slices delivered in Sprints 10–11**

### Objectives

Expand file intelligence beyond the initial PDF implementation.

### Delivered in Sprint 10

- Content-based DOCX recognition from OOXML package parts; arbitrary ZIP archives remain ZIP files.
- Explicit DOCX extraction admission and result retrieval through the existing authorized API and durable processing-operation worker.
- DOCX core properties and ordered paragraph, heading, and table extraction using `python-docx`.
- Dedicated DOCX extraction persistence with lease-fenced, atomic operation completion.
- Configured input, archive-entry, expanded-archive, output, block, table-cell, and wall-time bounds.
- Unit, API, worker-lifecycle, persistence, and stale-lease coverage.

### Delivered in Sprint 11

- Content-based XLSX recognition distinct from arbitrary ZIP, DOCX, XLSM, XLTX, XLSB, and other unsupported OOXML packages.
- Independent package validation for required content types and relationships, unsafe/duplicate/encrypted entries, external targets, archive limits, and XML/shared-string resource bounds.
- Workbook properties, 1900/1904 date system, ordered worksheet names/visibility/observed bounds, and typed non-empty/formula cell extraction.
- Formula text and optional workbook-stored cached results are preserved; formulas are not executed or calculated.
- Durable admission, worker execution, operation-generic lease renewal, fenced batched persistence, authorized result retrieval, and keyset-paginated cell retrieval reuse the existing processing lifecycle.
- Configured input, archive, worksheet, physical-cell, cell-content, output, coordinate, XML-depth, shared-string, and process wall-time bounds. Under M10, PDF/DOCX/XLSX/TXT/CSV parser children and registered transformations use the shared Linux sandbox; TXT probes passed PR #31 main CI and CSV probes passed PR #33 main CI run `51809299275`. Non-Linux runs/production escape boundaries are not certified.
- Unit, package-security, API, tenant-isolation, cancellation, stale-lease, persistence, and PDF/DOCX regression coverage.

### Delivered in Sprint 21

- Durable CSV and plain-text extraction through the existing processing-operation worker, leases, retries, and fenced completion transaction.
- Bounded TXT extraction for UTF-8 and BOM-marked UTF-16, with ordered line persistence, keyset-paginated retrieval, and explicit encoding, malformed-input, size, line-count, output, timeout, and parser-overload handling.
- Shared result provenance for PDF, DOCX, XLSX, CSV, and TXT: source file identity, source SHA-256, processing operation, extractor version, and creation time; historical results retain a `legacy` version marker.
- Consistent authorized result responses and format-specific structured previews, with operation links and safe user guidance for failures.
- Unit, malformed-input, provenance, API, worker-lifecycle, PostgreSQL, authorization, frontend, lint, formatting, and production-build verification.

Supported extraction formats: PDF, DOCX, XLSX, CSV, and TXT.

### Deferred beyond M5

OCR, scanned-document recognition, image extraction, advanced reconstruction, AI extraction, embeddings, XLS/XLSB, spreadsheet editing/formatting/charts, and formula calculation are future work outside M5; they are not outstanding M5 completion requirements.

Supported extraction results preserve their suitable format-specific structure rather than flattening every format into a single content representation.

## 11. M6 — Transformation Engine

**Status: Completed — M6 acceptance verified on 2026-12-15**

### Objectives

Introduce controlled and verifiable file transformations.

### Sprint 19 foundation

- Shared deterministic transformation contract with declared source/target formats, registry-backed capability discovery and planning, input/output validation, and common output metadata and provenance.
- Initial registry-backed transformations: XLSX → CSV, CSV → JSON, and JSON → CSV.
- Project-scoped, authenticated capability discovery and transformation execution/status/output APIs.
- React workflows for capability discovery, configuration where applicable, operation monitoring, output preview, and download.
- Durable worker execution using existing operation leases, fencing, retries, authorization, storage abstractions, and output publication; source assets remain unchanged.
- Focused initial unit, API, worker, integration, and frontend coverage.

### M6 acceptance completed

- Final supported matrix: XLSX → CSV, CSV → JSON, JSON → CSV, CSV → XLSX, JSON → XLSX, XLSX → JSON, JSON → HTML, and CSV → HTML.
- All pairs use the registry and one durable PostgreSQL transformation record, processing operation, lease/fencing, retry/failure, output publication, and provenance lifecycle; no parallel queue or schema migration was added.
- Generic project-authorized APIs and React discovery/submission/status/download now cover each capability; malformed requests, unavailable sources, unsafe HTML, formula values, size limits, source/output hashes, and output media types are validated.
- XLSX → JSON requires completed source-hash-matched extraction and emits sparse coordinates with cached formula values only. Spreadsheet output writes text cells and enforces XLSX row/column/cell limits.
- Closeout verification: complete backend and frontend test suites, Ruff, mypy, TypeScript production build, generated OpenAPI contract parity, fresh PostgreSQL migration/Alembic parity, and Microsoft Edge workflow; see [`M6_TRANSFORMATION_ENGINE_CLOSEOUT.md`](M6_TRANSFORMATION_ENGINE_CLOSEOUT.md).
- Authenticated browser acceptance: PR #44 main run `51933848348` exercised all eight registered pairs through the real API and worker, checking completed operations, output metadata/media types, and downloads. These sample assertions do not constitute independent transformation-quality adjudication.

### Deferred beyond M6

- Transformation chaining, HTML as a source format, other spreadsheet formats, and PDF/DOCX conversions remain outside the declared M6 contract.
- Inline transformation previews are not promised; generated outputs are downloaded as authorized file assets.
- M10 adds Linux Landlock/seccomp and CPU/memory limits to registered transformation child processes. Non-Linux development and production container-escape boundaries remain outside that CI evidence.

Transformations should be composable without creating unnecessary dependencies between format adapters.

## 12. M7 — Asynchronous Processing Infrastructure

**Status: PARTIAL — implementation complete; the status changes to PASS after independent review, merge, green CI on the merge commit, and acceptance**

[`M7_EXIT_CRITERIA.md`](M7_EXIT_CRITERIA.md) defines the measurable exit criteria, their tests, and the boundary with M11.

### Objectives

Expand the existing durable worker foundation into a reusable processing execution system.

### Delivered through Sprint 17

- PostgreSQL-backed durable processing operations with worker claims, bounded retries, lease renewal, and generation fencing.
- Durable file deletion, storage write intents, process-shared filesystem coordination, and an existing purge worker.

### Sprint 18 — Worker operations and recovery

- Live lifecycle counts, pending age, expired processing leases, and recent safe failure diagnostics.
- Platform-operator-protected operation filtering, pagination, details, retry, and lease recovery APIs.
- Transactional recovery that uses PostgreSQL time and row locks, advances the worker fencing generation, respects retry policy, and preserves file tombstones.
- React operations dashboard with automatic/manual refresh, filters, diagnostics, and confirmed retry/recovery controls.

### M7 reliability closeout

- PostgreSQL worker-process registry for registration and processing readiness, lifecycle, heartbeats, stale detection, and bounded operational history.
- Graceful worker shutdown, continued polling after recoverable iteration errors, and worker health visibility in operator dashboard and metrics.
- Automatic expired-lease reclaim records recovery history and advances fencing; exhausted stale work transitions to `needs_attention` with a safe diagnostic code.
- Dashboard exposes due retry backlog, oldest due retry, worker counts by type, and active operation counts; operator endpoints retain fenced, state-checked retry/recovery.
- PR #30 main CI run `51794649239` passed a PostgreSQL worker-process kill/lease-expiry/restart integration test; production watchdog supervision, alert delivery, and external time-series retention remain deferred.
- Operator-protected `GET /health/metrics/prometheus` emits bounded Prometheus 0.0.4 gauges from the existing rolling snapshot; PR #51 main run `51946301932` passed the renderer, label escaping, worker-ID omission, and unauthenticated-access tests as part of the full suite.

### M7 completion

- A reconstruction worker that resumes after a newer attempt took over can no longer delete the objects of that attempt.
- Manual retries and recoveries, and automatic lease reclaims, are recorded in an append-only history with actor, reason, and state before and after.
- The metrics cover every unfinished operation instead of those created in the last 30 days, and add claimable work, due retries, active attempts, and exhausted operations.
- Prometheus alert rules are version-controlled and tested with `promtool`.

### Deferred beyond M7

- Generalized reusable scheduling beyond the current operation-specific worker dispatch.
- Production scrape configuration with a scrape-only credential, external time-series retention, alert delivery, and deployment-level process supervision (M11).
- Broader scheduling/orchestration for additional worker types.

The processing worker executes PDF, DOCX, XLSX, CSV, TXT, project inventory, transformation, file-purge, and AI analysis operations. Worker liveness is diagnostic; durable operation and lease state remains PostgreSQL-authoritative. M7/M8 do not introduce another queue or microservice.

## 13. M8 — AI Intelligence Integration

**Status: Complete — M8 acceptance verification passed on 2026-12-15**

### Objectives

Introduce AI-assisted interpretation without making core file operations dependent on external AI services.

### Delivered capabilities

- Provider-independent contracts, registry/factory, deterministic test adapter, and Gemini Interactions API adapter (`v1beta`, stateless `store=false` request).
- Optional `AI_PROVIDER=none|gemini`; missing Gemini credentials leave the application usable and report the provider as unavailable without startup failure.
- File intelligence, project intelligence, and advisory reconstruction planning on bounded selected evidence; observed facts, inferences, recommendations, confidence, citations, and limitations are validated with Pydantic.
- Durable AI admission, idempotency, result persistence, retries, recovery, lease fencing, project-scoped quotas, and operator visibility reuse the processing-operation lifecycle.
- Authenticated capability, submission, list/detail, and platform-operator diagnostics APIs with project/workspace authorization.
- Project-files AI panel for availability, submission, progress, evidence, confidence/inference labels, recommendations, retry guidance, and disabled/permission states.
- Secret redaction, sensitive-filename exclusion, source checksum verification, bounded excerpts and responses, request timeout, per-worker concurrency, and daily project request limits.
- Verification: 965 backend tests passed and 15 platform-specific skips; 102 frontend tests passed; TypeScript/Vite build, OpenAPI check (42 paths/53 operations/78 schemas), targeted Ruff/mypy, and fresh PostgreSQL migration passed.

### Deferred beyond M8

- Live Gemini verification (no API key was available); actual provider quota and data-handling terms remain account/region/model dependent.
- Claude/OpenAI/local adapters, embeddings, retrieval, autonomous agents, and executable reconstruction.
- Per-workspace quota accounting, global cross-worker provider concurrency coordination, and hard token-based accounting; current request limits are per project/per worker with provider-reported token metadata where available.
- Prompt injection cannot be eliminated; M8 treats content as untrusted data and restricts evidence, output, tools, and execution, but model behavior remains probabilistic.

Deterministic extraction and validation remain authoritative for facts derived directly from file content.

## 14. M9 — Search and Retrieval

**Status: Completed — M9 acceptance verification passed on 2026-12-16**

### Objectives

Make extracted file content searchable and retrievable.

### Delivered capabilities

- Authenticated, project-scoped PostgreSQL full-text search over PDF, DOCX, XLSX, CSV, and TXT extracted content, plus filenames.
- `simple`-configuration `websearch_to_tsquery`, phrase and multi-term queries, `ts_rank_cd` relevance, deterministic tie-breaking, and bounded `ts_headline` excerpts.
- Expression GIN indexes for existing extracted-content formats plus TXT lines and file names; PostgreSQL maintains these indexes in the same transaction as extraction rows.
- File-availability and completed-extraction-operation predicates in the result query; tombstones are excluded immediately and purge removes all extraction families.
- A validated search API with optional format filtering, 1–50 result pages, offsets capped at 5,000, score, extraction provenance, and explicit continuation metadata.
- Project-files search UI with safe highlighting, result metadata, abortable query requests, empty/loading/error states, and load-more pagination.
- Regression coverage for format search, filename matching, multi-term and phrase matching, failed/deleted extraction exclusion, authorization, pagination, GIN plans, duplicate/retried extraction persistence, and TXT purge cleanup.
- Authenticated browser acceptance: PR #47 main run `51938766777` searched completed TXT extraction through the project UI/API, verifying the selected-format result, excerpt, and extraction link. PR #49 main run `51942287921` verifies viewer search access and a 404 after membership revocation; PR #55 main run `51955104322` verifies a separate workspace owner receives 404 before membership is granted. These synthetic journeys are not corpus-scale performance or exhaustive cross-tenant evidence.
- Architecture/API, recovery, migration, test, performance, and limitation documentation in [`M9_SEARCH_AND_RETRIEVAL.md`](M9_SEARCH_AND_RETRIEVAL.md).

### Deferred beyond M9

- Embeddings, vector and hybrid search, OCR/search over images, fuzzy matching, and stemming/custom language configurations.
- Cursor pagination and cross-project/global search.

PostgreSQL extraction rows remain the source of truth; no external search engine, search queue, embedding service, or independent index store is part of M9.

## 15. M10 — Security, Reliability and Scale

**Status: PARTIAL — see the M0–M12 acceptance matrix**

### Objectives

Strengthen operational safety and reliability as supported workloads expand.

### Delivered capabilities

- Added an ASGI request-body limit before FastAPI JSON/multipart parsing; ordinary requests default to 1 MiB (configurable to 16 MiB), and uploads receive only the configured file limit plus bounded multipart overhead.
- Preserved existing server-side JWT, workspace-role, project-resource, search, transformation, and download authorization boundaries.
- Preserved bounded upload staging, format/archive/parser work, search pagination, PostgreSQL-backed operation state, idempotency, leases, fencing, retries, deletion, and purge behavior.
- Kept PostgreSQL as the source of truth; Redis/Celery remain execution and health infrastructure.
- Preserved liveness/readiness separation, allowlisted structured logs, request IDs, sanitized errors, and authenticated aggregate metrics.
- Added Linux Landlock/seccomp/resource-limited child processes for PDF, DOCX, XLSX, TXT, CSV, and registered transformations, reusing one sandbox implementation. TXT enforcement passed PR #31 main CI run `51802255526`; CSV enforcement passed PR #33 main CI run `51809299275`.
- Added persistent-object byte accounting, project and aggregate persistent quotas, a global staging reservation cap, fail-closed handling for unknown sizes, and an operator reconciliation path.
- PR #22 main CI run `51646714002` passed all seven jobs, including the full backend suite, staging reservation concurrency, parser/runtime acceptance, browser E2E, and coordinated restore. Exact CI/local evidence and limitations are in [`M10_SECURITY_RELIABILITY_SCALE.md`](M10_SECURITY_RELIABILITY_SCALE.md).

- Extended the download limit to reconstruction archives and output packages, disabled response temporary-file spooling in Nginx, kept the rate limits over all processes during and after a Redis outage, and added an operator retry for operations that a full disk exhausted.
- Added shared rate limits, limits for slow and concurrent transfers, free-space checks for the storage, staging, and temporary volumes, an append-only security audit trail, security events, volume metrics and alerts, and a repeatable load and failure test.

[`M10_EXIT_CRITERIA.md`](M10_EXIT_CRITERIA.md) defines the measurable exit criteria, their verdicts and tests, and the boundary with M11.

### Known limitations

- The free-space checks are not a hard quota. A fixed size for each volume belongs to M11.
- The load test uses small synthetic files on one machine. It is not a capacity figure for production.
- No penetration test or container-escape review has been carried out. Both need an independent assessor.
- Malware scanning and scheduled storage reconciliation were added by M2.

## 16. M11 — Production Readiness and Release

**Status: PARTIAL — deployment foundation and a CI restore drill are evidenced; production operation remains environment-dependent**

### Objectives

Prepare ForgeStruct for dependable deployment and ongoing maintenance.

### Delivered capabilities

- Docker Compose deployment for the API, built frontend/reverse proxy, PostgreSQL, Redis, registration worker, and processing worker, using private networks and persistent volumes.
- Explicit production secret, debug, host allowlist, and persistent storage validation; local development retains local-only sample secrets.
- Same-origin Nginx `/api` proxying, SPA fallback, request limits, security headers, optional certificate-mounted HTTPS, and service health checks.
- Explicit Alembic migration service, database-only backup/restore, and a coordinated database/storage/staging backup-set command with checksums and safe disposable restoration.
- Storage inventory supports read-only checks, unknown local size reconciliation, and explicit orphan cleanup; a Compose service runs local reconciliation and age-gated cleanup. Total quota backup/restore CI uses an isolated Compose project.
- Separate liveness, infrastructure readiness, and database-backed worker-health diagnostics; restart, backup, restore, HTTPS, and operator runbooks in [`M11_PRODUCTION_READINESS.md`](M11_PRODUCTION_READINESS.md).
- Deployment verification scope and limitations are reported in the M11 runbook; public HTTPS and real production operations still require operator infrastructure, domain/certificates, protected secrets, external backup storage, and ownership.

### Deferred beyond M11

- Alert delivery for storage reconciliation, backup pruning schedules, managed certificate renewal, CI/CD release automation, multi-host orchestration, and production-scale load/performance certification remain open.

## 17. Current Development Position

**M0–M12 are in final acceptance; M13 has not started.** The current matrix at `docs/M0_M12_ACCEPTANCE_MATRIX.md` records **9 PASS, 4 PARTIAL, 0 NOT VERIFIED** milestones. Do not start M13 until all original M0–M12 criteria pass with appropriate CI, operational, and independent evidence.

The latest code-bearing main CI run recorded here, `51962366815` on PR #59's merge commit, passed all seven jobs, including reconstruction-session reader/outsider authorization, the inherited search journeys, Linux/runtime enforcement, and the M12 browser workflow. PR #57 main run `51958640626` passed the non-deleting local storage-reconciliation smoke without starting the long-running maintenance daemon. PR #55 main run `51955104322` verifies second-owner search denial; PR #53's main run `51950545612` verifies the periodic runner/backup-quiescence tests; PR #51 main run `51946301932` verifies the Prometheus exporter; PR #44 main run `51933848348` records all eight transformations; PR #47 main run `51938766777` verifies owner TXT search; PR #49 main run `51942287921` verifies viewer search access and denial after membership revocation. Neither exporter nor maintenance profile establishes production scrape/alert delivery; hosted checks also do not establish production DNS/HTTPS, off-host backup, worker/broker TLS, physical-volume capacity, container-escape certification, corpus-scale search performance, or held-out reconstruction quality. See [`docs/M0_M12_ACCEPTANCE_MATRIX.md`](M0_M12_ACCEPTANCE_MATRIX.md), [`M10_SECURITY_RELIABILITY_SCALE.md`](M10_SECURITY_RELIABILITY_SCALE.md), and [`M11_PRODUCTION_READINESS.md`](M11_PRODUCTION_READINESS.md) for scope and remaining criteria.

PR #20 superseded the PR #18 verification cited above: main CI run `51628923043` also passed all seven jobs, including the backup-set retention checks. Production/off-host verification remains open.

PR #22 supersedes the PR #20 verification above: main CI run `51646714002` passed all seven jobs, including aggregate staging reservations. Physical storage, off-host retention, and production restore remain open.

PR #24 supersedes the PR #22 verification above: main CI run `51669534443` passed all seven jobs, including the S3-compatible emulator backup/restore round trip. Production cloud policy, KMS/lifecycle, and off-host operations remain unverified.

PR #25 is a documentation-only refresh; main run `51674030804` re-ran all seven jobs successfully against the PR #24 code baseline. No production or held-out quality claims are added.

PRs #26–#29, #45–#46, #48, #50, #52, #54, and #58 refreshed acceptance and operational documentation without application-code changes. PR #30 added M7 worker process-restart recovery coverage, PR #31 added TXT parser isolation, PR #33 added CSV parser isolation, PR #35 expanded second-owner resource denial, and PR #37 added viewer-role and post-revocation checks. PR #41 added viewer write-denial and file-purge browser coverage; its main run `51837245697` passed all seven jobs. PR #44 added all-eight-transformation browser coverage; PR #47 added authenticated owner TXT-search coverage, PR #49 added viewer search access plus post-revocation denial, and PR #55 added the separate-workspace owner 404 check. PR #51 added operator-protected Prometheus export, PR #53 added opt-in local reconciliation, PR #57 added a non-deleting reconciliation smoke, and PR #59 added reconstruction-session reader/outsider checks. PR #59 main run `51962366815` passed all seven jobs. M0–M12 is now **9 PASS / 4 PARTIAL / 0 NOT VERIFIED**; production and independent evidence remain open.

## 18. Delivery Strategy

ForgeStruct follows a working-software-first delivery strategy:

1. Define a concrete capability.
2. Implement its smallest complete vertical slice.
3. Add focused unit and integration coverage.
4. Run regression checks.
5. Update engineering documentation.
6. Commit and push the completed sprint.
7. Move to the next capability.

The goal is a maintainable, extensible platform built through verified engineering increments—not premature implementation of every planned subsystem.

## 19. M12.6 — Faithful Reconstruction Generation

**Status: Implementation merged and CI-verified for its tested scope; M12 overall remains PARTIAL.**

- Deterministic generation consumes the pinned source manifest and exact report/plan revisions, emits a separate React + TypeScript + Vite project, and records normalized paths, per-file hashes, archive hash, provenance, exclusions, uncertainty, and generator/toolchain versions.
- Static HTML becomes React/TSX where supported; dynamic pages that require source-native script/form behavior remain in the generated source-document frame and are explicitly identified as a limitation.
- The existing durable processing worker now sequences generation, mandatory isolated security/type/build validation, and eligible packaging. It does not execute user scripts, lifecycle hooks, source build configs, or user-selected commands.
- Published revisions and packages are immutable and parent-project scoped. Project deletion uses a tombstone and the existing retryable purge worker; output objects are retained until authorized deletion, and project deletion does not complete while dependent storage intents remain.
- PR #57 main CI run `51958640626` passed the backend/migration checks, generated-project Docker validation, authenticated browser workflow, and non-deleting reconciliation smoke; it also passed the coordinated restore drill and CSV processing/sandbox tests. Local database/runtime setup limitations are not substituted for CI evidence. Independent held-out adjudication, behavior-equivalence acceptance, broader cross-account browser coverage, production TLS/network enforcement, and production readiness remain open; see the M0–M12 matrix before starting M13.
