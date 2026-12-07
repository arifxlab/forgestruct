# ForgeStruct — Product Roadmap

**Document Version:** 0.5
**Project:** ForgeStruct
**Last Updated:** 2026-12-07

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
| M5 | Document Processing and Extraction | In Progress; DOCX vertical slice delivered |
| M6 | Transformation Engine | Planned |
| M7 | Asynchronous Processing Infrastructure | Planned |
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
- Extraction versioning is not implemented.
- Duplicate extraction is rejected rather than automatically replaced.

### Delivery principle

Build complete, testable format-specific vertical slices before expanding into generic document-processing infrastructure.

## 10. M5 — Document Processing and Extraction

**Status: In Progress; Sprints 10–11 DOCX and XLSX vertical slices delivered**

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

### Planned capabilities

- Additional document formats.
- Shared extraction contracts.
- Document-level and section-level representations.
- Extraction versioning.
- Processing diagnostics.
- Format-specific adapters.
- Consistent validation behavior.

DOCX and XLSX are delivered M5 format slices. XLS/XLSB/CSV, spreadsheet editing, formatting and charts, formula calculation, frontend work, and further structured formats remain deferred.

Implementation should be driven by concrete use cases and complete vertical slices.

## 11. M6 — Transformation Engine

**Status: Planned**

### Objectives

Introduce controlled and verifiable file transformations.

### Planned capabilities

- Explicit transformation operations.
- Input and output validation.
- Transformation configuration.
- Transformation history.
- Output artifact registration.
- Versioned transformation results.
- Failure and retry handling.

Transformations should be composable without creating unnecessary dependencies between format adapters.

## 12. M7 — Asynchronous Processing Infrastructure

**Status: Planned**

### Objectives

Expand the existing durable worker foundation into a reusable processing execution system.

### Planned capabilities

- Further processing scheduling and operational monitoring beyond the current PDF/DOCX/XLSX worker path.
- Processing job lifecycle.
- Reusable worker scheduling and execution.
- Retry policies.
- Lease and recovery mechanisms.
- Processing status and diagnostics.
- Operational monitoring.

The durable processing worker currently executes PDF, DOCX, and XLSX extraction operations. Broader scheduling, reusable orchestration, and operational monitoring remain future work.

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
- Recovery procedures.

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

**Sprint 11 — durable XLSX extraction on the shared processing worker.**

Sprint 11 adds content-based XLSX detection, independent OOXML validation, bounded typed workbook extraction, normalized persistence, fenced durable processing, authorized pagination, and resource/cancellation tests while preserving the existing PDF and DOCX behavior.

**Sprint 11 implementation and targeted verification are complete; the full required test suite and static/schema checks are pending. Disposable-database migration rollback verification remains deferred. Hard parser memory/CPU isolation, self-service identity, and an external identity provider remain deferred. No commit or push was performed.**

### Current verification record

The authoritative, current test, skip, Ruff, mypy, and Alembic results are maintained in the README's [Current verification](../README.md#current-verification) table. This avoids presenting results from different historical runs as if they were the latest verification.

The current full-suite result includes Windows-specific skips for symbolic-link creation. The current formatting result distinguishes the edited files from the repository-wide check, which still identifies unrelated formatting debt. Alembic current/check were read-only; a disposable-database downgrade/re-upgrade was not performed.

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
