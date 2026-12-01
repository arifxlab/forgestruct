
# ForgeStruct — Product and Engineering Roadmap

**Document:** Product and Engineering Roadmap
**Version:** 0.2
**Status:** Active — Evolving
**Last Updated:** 2026-12-01

---

## 1. Roadmap Philosophy

ForgeStruct will be developed incrementally, with a focus on architectural stability, measurable progress, and verified functionality.

Development will follow these principles:

- Establish infrastructure before application complexity.
- Implement deterministic processing before AI enhancements.
- Introduce abstractions when real requirements justify them.
- Build specialized adapters independently.
- Preserve original user data throughout transformations.
- Verify every meaningful capability.
- Avoid premature microservices and unnecessary dependencies.
- Treat data integrity and recovery as architectural requirements, not optional hardening.
- Distinguish implemented capabilities from designed and planned capabilities.

Milestones are dependency-driven rather than tied to arbitrary calendar deadlines.

## 2. Development Overview

| Milestone | Name | Primary Outcome |
|---|---|---|
| M0 | Engineering Foundation | Reproducible development environment |
| M1 | Backend Foundation | Operational FastAPI application |
| M2 | File Management | Registration, metadata, and storage |
| M3 | Intelligence Engine Foundation | Processing contracts and orchestration |
| M4 | Adapter Architecture | Extensible format-specific processing |
| M5 | Initial File Intelligence | Working code and document analysis |
| M6 | Transformation System | Controlled transformation workflows |
| M7 | Verification and Reporting | Validated outputs and processing reports |
| M8 | AI Integration | Optional provider-independent AI capabilities |
| M9 | Web Application | Browser-based product experience |
| M10 | Desktop Application | Windows desktop experience |
| M11 | Hardening and Release | Security, reliability, and initial release |

---

## 3. Milestone M0 — Engineering Foundation

**Status:** In Progress

GitHub Actions CI and clean-checkout verification remain outstanding.

### Objective

Establish a professional monorepo, development environment, engineering documentation, and reproducible infrastructure.

### Deliverables

- Repository and directory structure.
- Product documentation.
- Architecture documentation.
- Engineering standards.
- Python dependency management.
- Docker development infrastructure.
- PostgreSQL and Redis.
- GitHub Actions CI.
- Automated quality checks.
- Initial security checks.
- Clean environment verification.

### Exit Criteria

- Repository structure is documented and verified.
- Required documentation exists.
- Python runtime is pinned.
- Dependencies resolve through the committed lockfile.
- Docker services start successfully.
- PostgreSQL connectivity is verified.
- Redis connectivity is verified.
- CI runs successfully.
- Secrets are excluded from version control.
- Clean checkout setup is reproducible.
- Changes are committed and pushed.

---

## 4. Milestone M1 — Backend Foundation

**Status:** Completed

The backend application, configuration, health checks, database integration, migrations, and automated quality checks are implemented.

### Objective

Establish the backend application architecture and operational API foundation.

### Deliverables

- FastAPI application entry point.
- Application configuration.
- Environment validation.
- Structured logging.
- Error handling.
- API versioning.
- Health and readiness endpoints.
- Database integration.
- SQLAlchemy 2 configuration.
- Alembic migrations.
- Initial dependency injection boundaries.
- Backend unit and integration tests.

### Exit Criteria

- Application starts reliably.
- Health endpoint returns valid responses.
- Database connection is verified.
- Database migrations execute successfully.
- Invalid configuration fails clearly.
- Structured errors are consistent.
- Automated tests pass.
- API documentation is accessible in development.

---

## 5. Milestone M2 — File Management Foundation

**Status:** In Progress

### Objective

Establish secure file registration, metadata management, durable storage, and reliable file lifecycle management.

### Deliverables

- Workspace and project data models.
- Ingestion batch model.
- File metadata model.
- Durable file registration operation model.
- File registration API.
- Storage abstraction.
- Local storage implementation.
- Durable staging subsystem.
- Cryptographic hashing.
- File size enforcement.
- File inventory and retrieval.
- File lifecycle states.
- Idempotent registration.
- Registration recovery and reconciliation.
- Initial upload and registration workflows.

### 5.1 Implemented Foundation

The following components have been implemented and verified.

**Domain persistence**

- Workspace, Project, IngestionBatch, and FileAsset persistence models.
- Project and ingestion-batch ownership relationships.
- Database constraints for file and batch integrity.
- File lifecycle status definitions.
- SQLAlchemy asynchronous database integration.

**Storage**

- StorageBackend structural protocol.
- Local filesystem storage implementation.
- UUID-based storage keys independent of original filenames.
- Atomic object publication without overwriting existing objects.
- Explicit storage errors and temporary-file cleanup handling.
- Storage backend factory with explicit rejection of unsupported S3 configuration.

**File acquisition and registration**

- Configurable maximum file size, defaulting to 100 MiB.
- Asynchronous chunk-based file staging.
- Incremental upload-size enforcement and SHA-256 calculation.
- Temporary staging-file cleanup.
- Staged-file metadata and content verification.
- File registration application service.
- Project-state validation.
- Optional ingestion-batch ownership and state validation.
- Database persistence and best-effort storage compensation.
- Cancellation handling for in-flight filesystem operations.

**Durable registration database foundation — Sprint 5A**

- FileRegistrationOperation persistence model.
- Six registration operation states:
  - PENDING.
  - PROCESSING.
  - RETRY_WAIT.
  - COMPLETED.
  - FAILED.
  - NEEDS_ATTENTION.
- Project-scoped idempotency-key uniqueness.
- Durable staging-key identity.
- Deterministic registration storage-location identity.
- Lease and retry-schedule database constraints.
- Nonnegative counter and file-size constraints.
- Project and ingestion-batch ownership integrity.
- Nullable unique FileAsset-to-registration-operation relationship.
- Alembic migration for the durable registration operation schema.
- PostgreSQL integration tests for registration operation constraints and relationships.

The database model and constraints establish the persistence foundation for recovery. They do not mean that the durable worker, staging lifecycle, or reconciliation workflow is already operational.

### 5.2 Remaining Work

**Durable registration lifecycle**

- Dedicated durable staging subsystem.
- Separation of incomplete uploads from ready staging objects.
- Durable registration admission and idempotency handling.
- PostgreSQL-backed worker claiming.
- Worker lease renewal and expiration recovery.
- Lease-generation fencing against stale workers.
- Deterministic, idempotent permanent storage publication.
- Existing-object content verification.
- Atomic database finalization of FileAsset and registration operation.
- Recovery from ambiguous database commit outcomes.
- Retry classification and backoff.
- NEEDS_ATTENTION investigation workflow.

**Staging and storage recovery**

- Staging cleanup coordination with registration admission.
- Safe cleanup of abandoned incomplete uploads.
- Cleanup of unreferenced ready staging objects.
- Recovery handling for missing staging content.
- Reconciliation of orphaned permanent storage objects.
- Detection of database references to missing permanent objects.
- Observable and retryable cleanup failures.

**Application interfaces**

- File registration and upload API endpoints.
- Authentication and resource-level authorization.
- File inventory and retrieval endpoints.
- Complete client-facing upload and registration workflows.

**File processing and security**

- Actual file-format identification and classification.
- Malware scanning and quarantine workflows.
- Multi-file and directory acquisition.

### 5.3 Exit Criteria

- Supported files can be registered through the application interface.
- Metadata is persisted correctly.
- File hashes are calculated and verified.
- Storage access is abstracted from application services.
- Invalid and oversized files are rejected.
- Original files remain protected.
- Registration is idempotent within its defined project scope.
- Durable staging survives application-process interruption within documented storage durability limits.
- Worker recovery handles expired leases and stale workers safely.
- Ambiguous database outcomes can be reconciled without blindly deleting potentially committed objects.
- Storage and database failure paths are tested.
- Orphaned and missing storage references can be detected and reconciled.
- Authentication and resource-level authorization protect file operations.
- Required unit and integration tests pass.

M2 remains in progress until its acceptance criteria are satisfied.

---

## 6. Milestone M3 — Intelligence Engine Foundation

**Status:** Planned

### Objective

Create the core contracts and orchestration lifecycle independently of individual file formats.

### Deliverables

- Processing request contracts.
- Processing context.
- Classification result contracts.
- Extraction result contracts.
- Analysis result contracts.
- Transformation plan contracts.
- Verification result contracts.
- Processing lifecycle.
- Structured processing errors.
- Engine orchestration boundaries.

### Exit Criteria

- Core contracts are validated.
- Processing stages have explicit interfaces.
- Engine orchestration does not depend on specific format libraries.
- Processing failures are represented consistently.
- Unit tests verify lifecycle behavior.

---

## 7. Milestone M4 — Adapter Architecture

**Status:** Planned

### Objective

Introduce specialized format adapters through consistent contracts.

### Deliverables

- Adapter interface specification.
- Adapter registry.
- Adapter capability discovery.
- Format identification interface.
- Adapter lifecycle.
- Adapter version metadata.
- Resource limit integration.
- Adapter conformance tests.

### Initial adapter candidates

- Plain text.
- JSON.
- CSV.
- Python source code.
- PDF.

### Exit Criteria

- Adapters register through a defined mechanism.
- Capabilities are discoverable.
- Unsupported formats fail gracefully.
- Adapters cannot bypass core resource policies.
- Conformance tests validate adapter behavior.

---

## 8. Milestone M5 — Initial File Intelligence

**Status:** Planned

### Objective

Deliver the first meaningful file understanding capabilities.

### Deliverables

- File identification.
- Content extraction.
- Structural analysis.
- Basic metadata enrichment.
- Python AST analysis.
- JSON structural inspection.
- CSV profiling.
- PDF text extraction.
- Structured analysis findings.
- Processing history.

### Exit Criteria

- Each supported format has explicit capabilities.
- Representative fixtures are tested.
- Malformed inputs are handled safely.
- Extraction and analysis results follow shared contracts.
- Results retain provenance.
- Deterministic analysis works without AI.

---

## 9. Milestone M6 — Transformation System

**Status:** Planned

### Objective

Build a controlled transformation lifecycle.

### Deliverables

- Transformation definitions.
- Transformation planning.
- Affected-resource identification.
- Change previews.
- User approval workflows.
- Execution management.
- Output isolation.
- Original-file preservation.
- Idempotency handling where applicable.
- Failure recovery.

### Exit Criteria

- Transformation plans are inspectable.
- Consequential operations require approval.
- Original files are protected.
- Execution failures are recoverable where possible.
- Generated artifacts are tracked.
- Transformation tests pass.

---

## 10. Milestone M7 — Verification and Reporting

**Status:** Planned

### Objective

Establish trustworthy output validation and understandable processing reports.

### Deliverables

- Verification contracts.
- Format-specific validators.
- Artifact integrity checks.
- Transformation verification.
- Structured reports.
- Processing history.
- Warning and failure reporting.
- Evidence and provenance tracking.

### Exit Criteria

- Every implemented transformation defines verification criteria.
- Verification runs independently of execution success.
- Invalid outputs are identified.
- Reports distinguish successful, failed, and partially successful operations.
- Results are traceable to their original inputs.

---

## 11. Milestone M8 — AI Integration

**Status:** Planned

### Objective

Introduce optional AI capabilities without coupling the core engine to external providers.

### Deliverables

- AI provider abstraction.
- Provider configuration.
- OpenAI integration.
- Anthropic integration.
- Local model integration evaluation.
- Prompt management.
- Structured AI responses.
- Token and cost tracking where available.
- AI provenance.
- Privacy controls.
- AI failure handling.

### Exit Criteria

- Core deterministic workflows work without AI.
- Providers can be replaced through defined contracts.
- External transmission respects user authorization.
- AI results are distinguishable from deterministic findings.
- Provider failures do not corrupt processing state.

---

## 12. Milestone M9 — Web Application

**Status:** Planned

### Objective

Deliver the browser-based ForgeStruct workspace.

### Technology

React and TypeScript.

### Deliverables

- Application shell.
- Authentication integration.
- Project workspace.
- File upload.
- File inventory.
- Processing job interface.
- Analysis result views.
- Transformation previews.
- Report inspection.
- Artifact downloads.
- Responsive layouts.

### Exit Criteria

- Users can manage projects.
- Supported files can be uploaded.
- Processing jobs can be monitored.
- Results can be inspected.
- Generated artifacts can be downloaded.
- UI workflows pass end-to-end tests.

---

## 13. Milestone M10 — Desktop Application

**Status:** Planned

### Objective

Deliver the initial Windows desktop application with local processing capability.

### Technology

Tauri 2 and React.

### Deliverables

- Desktop application shell.
- Secure filesystem integration.
- Local file selection.
- Directory acquisition.
- Local processing runtime integration.
- Processing workspace.
- Results inspection.
- Export workflows.
- Optional cloud connectivity.
- Desktop security configuration.

### Exit Criteria

- Application runs on supported Windows environments.
- Files can be selected securely.
- Local processing works independently of cloud AI.
- Desktop and shared engine contracts remain compatible.
- Filesystem permissions are appropriately restricted.
- Application packaging is reproducible.

---

## 14. Milestone M11 — Hardening and Initial Release

**Status:** Planned

### Objective

Prepare ForgeStruct for controlled real-world use.

### Deliverables

- Security review.
- Threat model validation.
- Dependency vulnerability checks.
- Resource exhaustion testing.
- Storage integrity testing.
- Backup and recovery procedures.
- Performance benchmarks.
- Observability.
- User documentation.
- Installation documentation.
- Release packaging.
- Versioning and release workflow.

### Exit Criteria

- Security findings are reviewed and addressed.
- Critical workflows pass regression tests.
- Processing limits are verified.
- Data integrity checks pass.
- Clean installation is documented.
- Release artifacts are reproducible.
- Known limitations are documented.

---

## 15. Cross-Milestone Engineering Requirements

The following requirements apply throughout development.

### Code Quality

- Ruff linting and formatting.
- Mypy type checking.
- Pytest automated testing.
- Consistent architectural boundaries.
- Reviewable changes.

### Security

- No committed secrets.
- Validated inputs.
- Restricted filesystem access.
- Controlled resource consumption.
- Secure handling of uploaded content.

### Reliability

- Structured failures.
- Traceable processing operations.
- Database migration discipline.
- Reproducible dependencies.
- Original data preservation.
- Explicit recovery behavior for cross-system operations.
- Observable cleanup and reconciliation failures.

### Documentation

Every significant implementation should update relevant documentation.

Architecture changes must be recorded in architectural decision records.

Documentation must distinguish implemented behavior from architectural decisions and future requirements.

### Git Discipline

Each completed sprint should have:

- Verified changes.
- Updated documentation.
- Passing quality checks.
- A meaningful commit.
- A successful push.

A sprint must not be marked complete solely because its code has been written.

---

## 16. Roadmap Governance

The roadmap is not a rigid promise that every proposed capability will be implemented.

Milestones may be reordered or refined when technical discoveries justify changes.

Changes affecting security, product scope, data integrity, or architectural boundaries require documented reasoning.

Every milestone must have explicit deliverables and measurable exit criteria.

Progress reporting must distinguish:

- **Implemented:** Code or configuration exists.
- **Verified:** Relevant tests or operational checks provide evidence.
- **Designed:** An architectural approach has been defined but not implemented.
- **Planned:** Work remains to be designed or implemented.

A database schema supporting a future workflow must not be reported as proof that the workflow is operational.

---

## 17. Current Project Status

**Current milestone:** M2 — File Management Foundation.

**Current work:** Sprint 5A — Durable File Registration Database Foundation.

**Completed milestones:**

- M1 — Backend Foundation.

### 17.1 Implemented and Verified

The following capabilities are implemented:

- Domain persistence models.
- Storage abstraction and local storage adapter.
- Backend storage factory.
- Asynchronous file staging.
- Incremental size enforcement.
- SHA-256 calculation.
- Staged-file verification.
- File registration service.
- Project and ingestion-batch validation.
- Database/storage integration.
- Durable registration operation model.
- Six-state registration lifecycle definitions.
- Database-enforced registration operation constraints.
- Project-scoped idempotency uniqueness.
- Staging and storage-location uniqueness.
- FileAsset-to-registration-operation relationship.
- PostgreSQL migration and integration tests.

### 17.2 Current Verification Baseline

Latest verified results as of 2026-12-01:

| Verification | Result |
|---|---|
| Pytest | 118 passed, 2 skipped |
| Total collected tests | 120 |
| Ruff lint | Passed |
| Ruff formatting | 60 files already formatted |
| Mypy | No issues in 33 source files |
| Alembic consistency check | No new upgrade operations |
| Database migration | `b8128cf55e81` applied |
| Migration head | `b8128cf55e81` |

The two skipped tests concern symbolic-link creation on Windows under the current environment's permissions.

### 17.3 Designed but Not Yet Implemented

The following architecture has been defined but is not operational:

- Dedicated durable staging subsystem.
- Durable registration admission workflow.
- PostgreSQL-backed recovery worker.
- Worker leases and lease renewal.
- Lease-generation fencing.
- Deterministic storage publication and content reconciliation.
- Atomic FileAsset and operation finalization.
- Recovery from ambiguous commit outcomes.
- Retry scheduling and backoff.
- Staging cleanup coordination.
- Automatic orphan and missing-object reconciliation.
- NEEDS_ATTENTION investigation workflow.

### 17.4 Remaining Implementation Focus

The immediate M2 focus is to implement the durable staging and registration lifecycle using PostgreSQL as the source of truth.

Subsequent work will implement worker recovery, storage reconciliation, API admission, authentication and authorization, file inventory, and complete upload workflows.

Actual file-format identification, malware scanning, and multi-file acquisition remain additional M2 requirements.

### 17.5 Project Progress

- M0 — Engineering Foundation: In Progress.
- M1 — Backend Foundation: Completed.
- M2 — File Management Foundation: In Progress.
- M3–M11: Planned.

M2 must satisfy its documented exit criteria before the project advances to M3.

The current Sprint 5A database foundation is a verified step toward durable registration, not completion of the file management milestone.
