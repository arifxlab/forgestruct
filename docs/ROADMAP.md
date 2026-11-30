# ForgeStruct — Product and Engineering Roadmap

**Document:** Product and Engineering Roadmap
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-30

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

Establish secure file registration, metadata management, and storage abstractions.

### Deliverables

- Project data model.
- File metadata model.
- File registration API.
- Storage abstraction.
- Local storage implementation.
- Cryptographic hashing.
- File size enforcement.
- File inventory.
- File lifecycle states.
- Initial upload and registration workflows.

### Implemented Foundation

The following components have been implemented and verified:

- Workspace, Project, IngestionBatch, and FileAsset persistence models.
- StorageBackend structural protocol.
- Local filesystem storage implementation.
- UUID-based storage keys independent of original filenames.
- Atomic object publication without overwriting existing objects.
- Explicit storage errors and temporary-file cleanup handling.
- Storage backend factory with explicit rejection of unsupported S3 configuration.
- Configurable maximum file size, defaulting to 100 MiB.
- Asynchronous chunk-based file staging.
- Incremental upload-size enforcement and SHA-256 calculation.
- Temporary staging-file cleanup.
- Staged-file metadata and content verification.
- File registration application service.
- Project-state and optional ingestion-batch validation.
- Database persistence and best-effort storage compensation.
- Unit and integration tests for staging, storage, and registration workflows.

### Remaining Work

- File registration and upload API endpoints.
- Authentication and resource-level authorization.
- File inventory and retrieval endpoints.
- Complete client-facing upload and registration workflows.
- Durable reconciliation of orphaned storage objects and database records
  referencing missing objects.
- Recovery handling for ambiguous database commit outcomes.
- Production-grade cross-system consistency guarantees.
- Actual file-format identification and classification.
- Malware scanning and quarantine workflows.
- Multi-file and directory acquisition.

### Exit Criteria

- Supported files can be registered.
- Metadata is persisted.
- File hashes are calculated correctly.
- Storage access is abstracted from application services.
- Invalid and oversized files are rejected.
- Original files remain protected.
- File registration tests pass.
- Storage and database failure paths are tested, with durable recovery and reconciliation mechanisms implemented.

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

### Documentation

Every significant implementation should update relevant documentation.

Architecture changes must be recorded in architectural decision records.

### Git Discipline

Each completed sprint should have:

- Verified changes.
- Updated documentation.
- Passing quality checks.
- A meaningful commit.
- A successful push.

---

## 16. Roadmap Governance

The roadmap is not a rigid promise that every proposed capability will be implemented.

Milestones may be reordered or refined when technical discoveries justify changes.

Changes affecting security, product scope, data integrity, or architectural boundaries require documented reasoning.

Every milestone must have explicit deliverables and measurable exit criteria.

---

## 17. Current Project Status

**Current milestone:** M2 — File Management Foundation.

**Current sprint:** Sprint 4 — File Staging and Registration Foundation.

**Completed milestones:**

- M1 — Backend Foundation.

**Implemented and verified:**

The domain persistence models, storage abstraction, local storage adapter,
backend factory, asynchronous file staging service, incremental size
enforcement, SHA-256 calculation, file registration service, and initial
database/storage integration tests are implemented.

The latest verified test baseline is 97 passed and 2 skipped (99 collected),
with Ruff linting, formatting, and Mypy checks passing.

File staging waits for in-flight filesystem worker operations to complete
before propagating cancellation, preventing write/cleanup races.

**Remaining implementation focus:**

Client-facing upload and registration APIs, file inventory, authentication
and authorization, and durable cross-system storage/database reconciliation.

M2 remains in progress. Its exit criteria must be satisfied before the
milestone can be marked complete.
