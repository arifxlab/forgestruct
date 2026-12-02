# ForgeStruct — Product Roadmap

**Document Version:** 0.3
**Last Updated:** 2026-12-02
**Product:** ForgeStruct
**Mission:** Universal File Intelligence & Transformation Platform

---

## 1. Product Vision

ForgeStruct is a backend platform for understanding, processing, transforming, and managing files through a consistent, extensible architecture.

The platform aims to provide:

- Reliable file acquisition and registration.
- Durable file storage and lifecycle management.
- Content-based format detection.
- Format-specific extraction and transformation.
- Normalized outputs across supported formats.
- Asynchronous processing and recovery.
- Secure, observable, and maintainable backend services.
- Future AI-powered file intelligence capabilities.

The product will be built through working vertical slices rather than infrastructure without usable functionality.

## 2. Engineering Principles

1. Build working capabilities incrementally.
2. Prefer simple, production-oriented implementations over premature abstraction.
3. PostgreSQL remains the source of truth for durable application state.
4. Keep storage, staging, and processing responsibilities separate.
5. Design asynchronous work for retries, idempotency, and failure recovery.
6. Treat all uploaded content as untrusted.
7. Keep interfaces explicit and testable.
8. Use open-source components where practical.
9. Verify meaningful changes with automated tests.
10. Distinguish implemented functionality from planned architecture.

## 3. Technology Direction

| Area | Technology |
|---|---|
| Backend API | FastAPI |
| Language | Python 3.12 |
| Validation | Pydantic |
| ORM | SQLAlchemy |
| Database | PostgreSQL |
| Migrations | Alembic |
| Cache / future coordination | Redis |
| Storage | Storage backend abstraction |
| Staging | Local durable staging implementation |
| Testing | pytest |
| Linting and formatting | Ruff |
| Static typing | mypy |
| Environment and dependencies | uv |
| Containerization | Docker and Docker Compose |

Technology choices may evolve as real product requirements emerge.

Redis and future task scheduling must not replace PostgreSQL as the authority for durable registration state.

## 4. Milestone Overview

ForgeStruct is organized into twelve major milestones.

| Milestone | Name | Current status |
|---|---|---|
| M0 | Engineering Foundation | In Progress |
| M1 | Backend Foundation | Completed |
| M2 | File Management Foundation | In Progress |
| M3 | File Intelligence and Format Detection | Planned |
| M4 | PDF Intelligence | Planned |
| M5 | Document Processing and Extraction | Planned |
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
- Python project configuration.
- uv-based dependency management.
- Docker Compose development infrastructure.
- Environment configuration.
- Ruff linting and formatting.
- mypy static typing.
- pytest test infrastructure.
- Engineering and product documentation.
- Structured logging foundation.
- Request context and tracing foundation.
- Standardized API error handling.

### Remaining

- GitHub Actions CI workflow.
- Clean-checkout verification.
- Automated enforcement of the agreed quality checks.

M0 remains in progress until the outstanding engineering workflow is verified.

## 6. M1 — Backend Foundation

**Status: Completed**

### Objectives

Establish the core backend architecture and persistence foundation.

### Delivered

- FastAPI application foundation.
- Application configuration.
- PostgreSQL integration.
- SQLAlchemy database layer.
- Alembic migration infrastructure.
- Initial domain schema.
- Health endpoints.
- Structured application errors.
- Request logging and context propagation.
- Initial storage abstraction and local storage foundation.

## 7. M2 — File Management Foundation

**Status: In Progress**

### Objectives

Build reliable file acquisition, staging, registration, and permanent storage lifecycle management.

### 7.1 Delivered implementation

**Sprint 1 — Storage Foundation**

- Storage backend abstraction.
- Local storage implementation.
- Storage configuration.
- Storage-related tests.

**Sprint 2 — Staging and Registration Foundation**

- Initial file staging and registration services.
- File registration domain foundation.
- Associated tests.

**Sprint 5A — Durable Registration State**

- `FileRegistrationOperation` model.
- Registration lifecycle states.
- Database relationships and constraints.
- Migration and persistence tests.

**Sprint 5B — Durable Staging**

- Durable local staging abstraction.
- Incoming and ready staging lifecycle.
- Storage object inspection.
- Actual object size and SHA-256 verification.
- Staging failure and concurrency tests.

**Sprint 5C — Registration Admission**

- Project lifecycle validation.
- Optional ingestion batch validation.
- Staged content verification.
- Project-scoped idempotency.
- PostgreSQL advisory-lock coordination.
- Durable PENDING operation creation.

**Sprint 5D — Durable Registration Worker**

- PostgreSQL-backed worker claims.
- `FOR UPDATE SKIP LOCKED` claim behavior.
- Lease ownership and renewal.
- Generation-based fencing.
- Bounded retry scheduling.
- Permanent storage publication and verification.
- Matching existing-object reuse.
- Atomic FileAsset creation and operation completion.
- Worker `run_once()` execution.

### 7.2 Remaining work

The following work is not included in the completed Sprint 5D implementation:

**Staging lifecycle**
- Abandoned partial-upload cleanup.
- Ready staging object cleanup.
- Automated staging janitor.
- Cleanup scheduling and safe lifecycle coordination.

**Storage recovery**
- Automated orphaned-object reconciliation.
- Missing-object detection and recovery.
- Operational repair workflow.
- Complete ambiguous-commit reconciliation.

**Worker operations**
- Long-running worker execution.
- Scheduler or deployment integration.
- Operational monitoring and recovery interface.
- Complete batch lifecycle aggregation.

**API and access control**
- Upload and registration endpoints.
- Project ownership enforcement.
- Registration status and inventory endpoints.
- API-level authentication and authorization coverage.

**File management**
- File inventory operations.
- File lifecycle management.
- Multi-file acquisition workflows.

M2 remains in progress. Completing durable registration does not mean the entire file management milestone is complete.

## 8. M3 — File Intelligence and Format Detection

**Status: Planned**

### Objectives

Determine file formats from actual content rather than trusting filenames or declared MIME types.

### Planned capabilities

- Signature and magic-byte detection.
- Extension and MIME consistency checks.
- Supported-format registry.
- Explicit unsupported-format results.
- Adapter selection.
- Detection confidence and diagnostics.
- Content validation boundaries.

The detection system must not rely exclusively on filename extensions.

## 9. M4 — PDF Intelligence

**Status: Planned — Next Product Vertical Slice**

### Objectives

Deliver the first complete format-specific intelligence capability.

### Planned capabilities

- Real PDF content detection.
- PDF metadata extraction.
- Page count extraction.
- Per-page text extraction.
- Normalized extraction results.
- Persistent extraction records.
- API access to extraction results.
- Real PDF fixtures and integration tests.
- Malformed and unsupported PDF handling.
- Resource limits and extraction failure reporting.

### Delivery principle

Build an end-to-end working PDF capability before expanding into a generic document-processing framework.

The initial implementation should remain small, testable, and production-conscious.

## 10. M5 — Document Processing and Extraction

**Status: Planned**

### Objectives

Expand file intelligence beyond the first PDF implementation.

### Planned capabilities

- Additional document formats.
- Normalized metadata and extraction structures.
- Page, section, and document-level content representation.
- Extraction versioning.
- Processing status and diagnostics.
- Consistent adapter contracts.
- Format-specific validation.

## 11. M6 — Transformation Engine

**Status: Planned**

### Objectives

Introduce controlled file transformations.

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

Expand the existing durable worker foundation into an operational processing system.

### Planned capabilities

- Long-running worker execution.
- Scheduling and deployment integration.
- Queue-backed acceleration where appropriate.
- Durable operation recovery.
- Worker health and observability.
- Staging cleanup workers.
- Storage reconciliation.
- Processing prioritization and concurrency controls.

PostgreSQL remains the correctness authority for durable operations. Redis or a task queue may support scheduling and throughput but must not become the only record of work.

## 13. M8 — AI Intelligence Integration

**Status: Planned**

### Objectives

Introduce AI capabilities where they provide measurable value.

### Planned capabilities

- LLM-based document understanding.
- Structured extraction.
- Document summarization.
- Classification.
- Entity and information extraction.
- Provider abstraction.
- Token and cost controls.
- Prompt and output versioning.
- Structured output validation.
- AI execution observability.

AI must remain an optional processing capability rather than a prerequisite for basic file registration and extraction.

## 14. M9 — Search and Retrieval

**Status: Planned**

### Objectives

Make extracted content searchable and retrievable.

### Planned capabilities

- Full-text search.
- Metadata filtering.
- Document chunking.
- Embedding generation.
- Vector search integration.
- Hybrid retrieval.
- Search result provenance.
- Project-scoped access enforcement.

## 15. M10 — Security, Reliability and Scale

**Status: Planned**

### Objectives

Strengthen the platform for larger workloads and production environments.

### Planned capabilities

- Comprehensive authentication and authorization.
- Tenant and project isolation.
- Malware scanning integration.
- Resource and file-size limits.
- Processing quotas.
- Rate limiting.
- Audit logging.
- Operational metrics.
- Storage lifecycle policies.
- Backup and recovery procedures.
- Concurrency and load testing.
- Security review and hardening.

## 16. M11 — Production Readiness and Release

**Status: Planned**

### Objectives

Prepare ForgeStruct for reliable deployment and external use.

### Planned capabilities

- Production deployment configuration.
- CI/CD pipeline.
- Environment-specific configuration.
- Database migration procedures.
- Worker deployment and supervision.
- Health and readiness monitoring.
- Operational documentation.
- Backup verification.
- Release procedures.
- Deployment smoke tests.

## 17. Current Engineering Status

### 17.1 Implemented and verified

- Engineering and backend foundations.
- Database schema and migrations.
- Storage abstraction and local storage.
- Durable registration operation state.
- Durable local staging.
- Registration admission and idempotency.
- PostgreSQL-backed operation claims.
- Lease ownership and renewal.
- Generation-based fencing.
- Retry scheduling.
- Permanent storage inspection and verification.
- Atomic registration completion.
- Worker `run_once()` execution.

### 17.2 Current verification baseline

**Latest full test suite:**

| Result | Count |
|---|---:|
| Passed | 314 |
| Skipped | 15 |
| Failed | 0 |
| Total collected | 329 |

All 15 skipped tests are related to Windows symbolic-link creation limitations in the current environment.

This is the current recorded baseline, not a substitute for the final consolidated Sprint 5 verification pass.

### 17.3 Known implementation boundaries

The following capabilities must not be represented as complete:

- Continuous worker daemon or scheduling integration.
- Automated staging janitor.
- Automated storage reconciliation.
- Complete ambiguous-commit recovery.
- Batch status aggregation.
- Full upload API authorization workflow.
- File format detection.
- PDF extraction and persisted intelligence results.
- Malware scanning.
- Production deployment and CI/CD.

### 17.4 Immediate next work

1. Complete consolidated Sprint 5 documentation.
2. Run the final repository verification checks.
3. Commit and push the completed durable registration lifecycle.
4. Begin M3/M4 implementation with the PDF intelligence vertical slice.

## 18. Delivery Strategy

ForgeStruct will progress through small, verifiable increments.

Each implementation increment should:

1. Solve a concrete product requirement.
2. Have a clear implementation boundary.
3. Include relevant automated tests.
4. Preserve existing behavior unless an intentional change is required.
5. Update relevant documentation.
6. Pass the agreed quality checks.
7. Be committed and pushed when the sprint is complete.

Avoid speculative infrastructure and repeated review cycles that do not move a working product capability forward.

Prefer completing a useful vertical slice over expanding abstractions for hypothetical future requirements.

---

**Current milestone:** M2 — File Management Foundation
**Current implementation:** Sprint 5D complete
**Next product capability:** PDF Intelligence
**Roadmap version:** 0.3
