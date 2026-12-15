# ForgeStruct — Product Roadmap

**Document Version:** 0.6
**Project:** ForgeStruct
**Last Updated:** 2026-12-15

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

ForgeStruct is organized into twelve product milestones.

| Milestone | Name | Current status |
|---|---|---|
| M0 | Engineering Foundation | In Progress |
| M1 | Backend Foundation | Completed |
| M2 | File Management Foundation | In Progress |
| M3 | File Intelligence and Format Detection | Implemented; closeout pending |
| M4 | PDF Intelligence | Implemented; Sprint 7 closeout pending |
| M5 | Document Processing and Extraction | Completed in Sprint 21 |
| M6 | Transformation Engine | Completed in Sprint 19 |
| M7 | Asynchronous Processing Infrastructure | Implemented in Sprint 18; PostgreSQL integration verification pending |
| M8 | AI Intelligence Integration | Planned |
| M9 | Search and Retrieval | Planned |
| M10 | Security, Reliability and Scale | Planned |
| M11 | Production Readiness and Release | Planned |

Milestones describe product capabilities. Sprint numbers describe implementation increments within those milestones; they are not interchangeable.

## 5. M0 — Engineering Foundation

**Status: In Progress**

### Objectives

Establish a reproducible development environment and maintainable repository.

### Delivered

- Repository and initial project structure.
- Python project and dependency management.
- Development environment configuration.
- Initial engineering documentation.
- Docker-based infrastructure foundation.
- Linting, testing, and static type-checking tools.

### Remaining

- Consolidated documentation and milestone alignment.
- GitHub Actions CI workflow.
- Clean-checkout verification.
- Final production-oriented development workflow.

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

## 7. M2 — File Management Foundation

**Status: In Progress**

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
- Separate registration worker process.

### Remaining

- Deployment-managed worker supervision and restart policies.
- Automated staging cleanup.
- Abandoned upload cleanup.
- Automated storage/database reconciliation.
- Full interruption and ambiguous-commit recovery testing.
- Operational repair tooling.
- Complete authenticated file-management API.
- Additional storage backend implementations.

The registration worker currently runs as a separate process and continuously polls for eligible operations. Deployment supervision, operational automation, and broader recovery tooling remain future work.

The completed registration lifecycle does not imply that all operational automation and recovery tooling is finished.

## 8. M3 — File Intelligence and Format Detection

**Status: Implemented; closeout pending**

### Objectives

Determine file formats from actual content rather than trusting filenames or declared MIME types.

### Delivered

- Content-based file format detection.
- Signature-based identification.
- PDF detection.
- ZIP detection.
- PNG detection.
- JPEG detection.
- GIF detection.
- Unknown-format handling.
- Unit coverage for supported detection behavior.

### Boundaries

Format recognition does not imply that every recognized format has a complete extraction implementation.

## 9. M4 — PDF Intelligence

**Status: Implemented; Sprint 7 closeout pending**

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
- Configured input, archive, worksheet, physical-cell, cell-content, output, coordinate, XML-depth, shared-string, and wall-time bounds; parser threads retain capacity and temporary-input ownership until exit.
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

**Status: Completed in Sprint 19**

### Objectives

Introduce controlled and verifiable file transformations.

### Delivered in Sprint 19

- Shared deterministic transformation contract with declared source/target formats, registry-backed capability discovery and planning, input/output validation, and common output metadata and provenance.
- Three registry-backed transformations: XLSX → CSV, CSV → JSON, and JSON → CSV.
- Project-scoped, authenticated capability discovery and transformation execution/status/output APIs.
- React workflows for capability discovery, configuration where applicable, operation monitoring, output preview, and download.
- Durable worker execution using existing operation leases, fencing, retries, authorization, storage abstractions, and output publication; source assets remain unchanged.
- Focused unit, API, worker, integration, and frontend coverage, including isolated PostgreSQL and browser verification.

### Remaining considerations

- Additional format pairs and transformation chaining remain future work; the registry is extensible but does not imply support for unimplemented transformations.
- The XLSX → CSV status page does not provide an inline preview; users can download and inspect the generated CSV.

Transformations should be composable without creating unnecessary dependencies between format adapters.

## 12. M7 — Asynchronous Processing Infrastructure

**Status: Complete — M7 acceptance verification passed on 2026-12-15**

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

### Deferred beyond M7

- Generalized reusable scheduling beyond the current operation-specific worker dispatch.
- Deployment-level process supervision, alert delivery, and Prometheus-compatible time-series export.
- Broader scheduling/orchestration for additional worker types.

The processing worker currently executes PDF, DOCX, XLSX, CSV, TXT, transformation, and file-purge operations. Worker liveness is diagnostic; durable operation and lease state remains PostgreSQL-authoritative. M7 does not introduce another queue or microservice.

## 13. M8 — AI Intelligence Integration

**Status: Planned**

### Objectives

Introduce AI-assisted interpretation without making core file operations dependent on external AI services.

### Planned capabilities

- Provider abstraction.
- Model configuration.
- Structured AI outputs.
- AI-assisted document understanding.
- Classification enhancement.
- Summary generation.
- Explainable processing results.
- Cost and usage controls.

Deterministic extraction and validation remain authoritative for facts derived directly from file content.

## 14. M9 — Search and Retrieval

**Status: Planned**

### Objectives

Make extracted file content searchable and retrievable.

### Planned capabilities

- Full-text search.
- Metadata filtering.
- Document chunking.
- Embedding generation.
- Vector search.
- Hybrid retrieval.
- Source references and provenance.

## 15. M10 — Security, Reliability and Scale

**Status: In Progress**

### Objectives

Strengthen operational safety and reliability as supported workloads expand.

### Planned capabilities

- Authentication and workspace role authorization (implemented in Sprint 9 for current API routes).
- Project-level access enforcement (implemented at the API boundary for current tenant routes).
- Upload and processing limits (partial; PDF input/pages/output/wall-time are bounded).
- Resource isolation (partial; bounded terminate/kill attempts report a surviving child, but do not guarantee its termination; no hard memory/CPU sandbox).
- Rate limiting.
- Security auditing.
- Liveness/readiness, allowlisted structured logs, and aggregate database metrics (implemented in Sprint 9).
- Reliability and load testing.
- Recovery procedures (processing-operation lease recovery implemented in Sprint 18; deployment-level procedures remain planned).

## 16. M11 — Production Readiness and Release

**Status: Planned**

### Objectives

Prepare ForgeStruct for dependable deployment and ongoing maintenance.

### Planned capabilities

- Deployment automation.
- CI/CD.
- Configuration and secrets management.
- Database backup and recovery.
- Operational documentation.
- Release versioning.
- API compatibility strategy.
- Production monitoring.
- Deployment verification.

## 17. Current Development Position

The current implementation is at:

**Sprint 18 — worker operations and safe recovery on the shared PostgreSQL-backed processing worker.**

Sprint 18 adds platform-operator queue visibility, filtered operation diagnostics, and transactional recovery/retry controls while preserving PostgreSQL as the source of truth and the existing file-deletion guarantees.

**Sprint 18 implementation is complete. All 593 database-independent backend tests passed (15 Windows symbolic-link skips), all 74 frontend tests passed, the frontend production build passed, Ruff lint and targeted mypy passed, and the migration is the Alembic head. The six PostgreSQL integration tests were collected but not run, and the migration was not applied, because the configured `forgestruct` database was not confirmed disposable. No commit or push was performed.**

### Current verification record

Sprint 18 verification is recorded above. Repository formatting is clean; repository lint reports 12 existing findings in two older Alembic revisions, with no Sprint 18 modules flagged. Alembic head inspection was read-only; a disposable-database migration or downgrade/re-upgrade was not performed.

The full suite also covers health/readiness and sensitive-data logging. The unavailability of OS-level PDF resource isolation is a known limitation; see [`OPERATIONS.md`](OPERATIONS.md).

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
