
# ForgeStruct — Software Requirements Specification

**Document:** Software Requirements Specification
**Version:** 0.5
**Last Updated:** 2026-12-17

## 1. Purpose

This document defines the functional and non-functional requirements of ForgeStruct.

It records the intended system behavior and distinguishes implemented capabilities from planned functionality.

## 2. Requirement Classification

### 2.1 Priority

| Priority | Meaning |
|---|---|
| P0 | Essential for safe and reliable operation |
| P1 | Important core functionality |
| P2 | Supporting or advanced functionality |
| P3 | Future enhancement |

### 2.2 Implementation Status

| Status | Meaning |
|---|---|
| Implemented | Present in the codebase and covered by relevant verification |
| Partial | Some behavior exists, but the full requirement is not delivered |
| Planned | Not yet implemented |
| Deferred | Intentionally postponed |

## 3. Functional Requirements

### 3.1 Application and Workspace Management

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-001 | The platform shall expose a backend API for application operations. | P0 | Implemented |
| FR-002 | The platform shall validate application configuration. | P0 | Implemented |
| FR-003 | The platform shall provide application health endpoints. | P0 | Implemented |
| FR-004 | The platform shall support project-scoped file management. | P1 | Partial |
| FR-005 | The platform shall enforce project-level authorization. | P0 | Implemented through workspace membership roles |

### 3.2 File Acquisition and Registration

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-010 | The platform shall accept file content through defined acquisition workflows. | P0 | Implemented |
| FR-011 | The platform shall support temporary file staging. | P0 | Implemented |
| FR-012 | The platform shall support durable staging and registration workflows. | P0 | Implemented |
| FR-013 | The platform shall verify file content integrity during registration. | P0 | Implemented |
| FR-014 | The platform shall maintain persistent file asset records. | P0 | Implemented |
| FR-015 | The platform shall maintain registration operation state. | P0 | Implemented |
| FR-016 | Registration operations shall support idempotency. | P1 | Implemented |
| FR-017 | Registration workers shall support claims, leases, and fenced mutations. | P0 | Implemented |
| FR-018 | Registration shall support retry and recovery foundations. | P1 | Implemented, including audited manual recovery |
| FR-019 | The platform shall automate staging cleanup and storage reconciliation. | P1 | Implemented for local storage; missing files are reported, not repaired |
| FR-020 | The platform shall provide a complete authenticated file-management API. | P1 | Partial; all currently exposed tenant routes are protected |

### 3.3 File Identification and Classification

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-021 | The platform shall identify supported formats from file content. | P0 | Implemented for the processed formats, and for further document, image, archive, media, data, and executable formats as classification only |
| FR-022 | Format detection shall not rely exclusively on filenames or declared MIME types. | P0 | Implemented |
| FR-023 | Unsupported or unknown formats shall be represented explicitly. | P1 | Implemented, including damaged and disguised files |
| FR-024 | The platform shall support format-specific classification beyond initial signature detection. | P2 | Implemented for DOCX and XLSX package content types and relationships; other OOXML spreadsheet types remain unsupported |

### 3.4 Content Extraction

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-030 | The platform shall extract content from explicitly supported formats. | P1 | Partial |
| FR-031 | Extracted content shall retain relevant structural information. | P1 | Implemented for PDF pages, ordered DOCX body blocks, and XLSX worksheets/cells |
| FR-032 | Extraction failures shall produce structured error information. | P0 | Implemented for PDF, DOCX, XLSX, CSV, and TXT worker failures with stable format-specific codes |
| FR-033 | Extraction shall respect configured resource limits. | P0 | Partial; PDF/DOCX/XLSX/TXT/CSV use bounded child processes with Linux CI evidence; production enforcement remains unverified |
| FR-034 | The platform shall distinguish empty content from failed extraction. | P1 | Implemented for PDF pages, empty DOCX bodies, and empty XLSX worksheets |
| FR-035 | The platform shall support extraction metadata and provenance. | P2 | Partial; PDF/DOCX/XLSX properties are retained, versioning remains planned |
| FR-036 | The platform shall persist normalized PDF extraction results. | P0 | Implemented |
| FR-037 | The platform shall persist per-page PDF text. | P1 | Implemented |
| FR-038 | The platform shall expose PDF extraction through an API. | P1 | Implemented |
| FR-039 | The platform shall support OCR for scanned documents. | P2 | Planned |
| FR-043 | DOCX extraction shall preserve core properties and the order of paragraphs, headings, and table content. | P1 | Implemented |
| FR-044 | DOCX extraction shall use the durable processing-operation lifecycle and expose authorized admission and retrieval APIs. | P1 | Implemented |
| FR-045 | XLSX extraction shall preserve workbook date system, ordered worksheet metadata, typed non-empty cells, formulas, and available workbook-stored cached values. | P1 | Implemented; formulas are not executed, and cell retrieval is paginated |
| FR-046 | XLSX extraction shall use the shared fenced processing lifecycle, normalized persistence, bounded parsing, and authorized APIs. | P0 | Implemented |

### 3.5 Structural Analysis

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-040 | The platform shall analyze extracted structures through format-specific adapters. | P1 | Planned |
| FR-041 | Analysis results shall follow shared contracts. | P0 | Planned |
| FR-042 | The platform shall identify supported structural problems and organizational opportunities. | P1 | Planned |

### 3.6 Relationship Discovery

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-050 | The platform shall identify relationships between files and their contents. | P2 | Planned |
| FR-051 | Relationships shall retain source references and provenance. | P1 | Planned |

### 3.7 Transformation Planning

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-060 | The platform shall describe transformations before execution. | P1 | Implemented through capability discovery |
| FR-061 | Transformation plans shall identify inputs, outputs, and configuration. | P1 | Partial; a submission records its source, transformation, and normalized options, but there is no separate plan to review |
| FR-062 | Transformation plans shall be validated before execution. | P0 | Implemented; admission validates the source, transformation, and options |

### 3.8 Transformation Execution

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-070 | The platform shall execute explicitly supported transformations. | P1 | Implemented for the eight pairs in `docs/TRANSFORMATIONS.md` |
| FR-071 | Original files shall remain unchanged by default. | P0 | Implemented as an architectural principle |
| FR-072 | Transformation outputs shall be registered as separate artifacts. | P1 | Implemented |
| FR-073 | Transformation execution shall record outcomes and failures. | P1 | Implemented |

### 3.9 Verification and Reporting

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-080 | The platform shall validate processing inputs. | P0 | Implemented |
| FR-081 | The platform shall provide structured API responses. | P0 | Implemented |
| FR-082 | The platform shall expose actionable processing errors. | P1 | Partial |
| FR-083 | The platform shall provide processing history and reports. | P2 | Planned |

### 3.10 AI Integration

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-090 | AI capabilities shall be optional for deterministic file operations. | P0 | Implemented as an architectural principle |
| FR-091 | The platform shall support configurable AI providers. | P1 | Implemented for `none` and Gemini; additional providers remain planned |
| FR-092 | AI-generated results shall be distinguishable from deterministic extraction results. | P0 | Implemented as separate AI-analysis records and advisory UI results |
| FR-093 | AI operations shall support usage and cost controls. | P1 | Partial; per-project daily request limits and provider usage metadata are implemented, but hard token/cost accounting is not |

### 3.11 Search and Retrieval

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-100 | The platform shall support full-text search over extracted content. | P1 | Implemented — PostgreSQL FTS across PDF, DOCX, XLSX, CSV, and TXT |
| FR-101 | The platform shall support metadata-based filtering. | P1 | Implemented — project and optional file-format scope |
| FR-102 | The platform shall support vector-based retrieval. | P2 | Planned |
| FR-103 | Retrieval results shall retain source references. | P1 | Implemented — file ID, source location, and extraction provenance |

## 4. Non-Functional Requirements

### 4.1 Security

| ID | Requirement | Status |
|---|---|---|
| NFR-001 | File content shall be treated as untrusted input. | Implemented |
| NFR-002 | Storage operations shall validate storage keys and prevent unsafe path access. | Implemented |
| NFR-003 | Original stored files shall not be overwritten during processing. | Implemented |
| NFR-004 | Database operations shall use parameterized ORM queries. | Implemented |
| NFR-005 | File processing shall prevent path traversal and unsafe filesystem access. | Partial |
| NFR-006 | Archive extraction shall defend against decompression bombs and malicious paths. | Partial; DOCX/XLSX ZIP central-directory, entry-count, per-member, and expanded-size bounds are checked before package construction or member parsing; package paths are validated and members are not filesystem-extracted |
| NFR-007 | Arbitrary uploaded executables shall not be executed by default. | Implemented as a design constraint |
| NFR-008 | Sensitive information shall be excluded from application logs wherever practical. | Implemented for application JSON logs through event/field allowlists |
| NFR-009 | Authentication and authorization shall protect sensitive project operations. | Implemented for exposed tenant APIs |

### 4.2 Reliability

| ID | Requirement | Status |
|---|---|---|
| NFR-010 | Durable application state shall be stored in PostgreSQL. | Implemented |
| NFR-011 | Database schema changes shall be versioned through migrations. | Implemented |
| NFR-012 | Registration worker operations shall support lease ownership and fencing. | Implemented |
| NFR-013 | Failed database operations shall roll back their transactions. | Implemented |
| NFR-014 | Storage and database consistency shall support reconciliation and recovery. | Partial |
| NFR-015 | Processing operations shall be recoverable after interruption. | Partial |

### 4.3 Maintainability

| ID | Requirement | Status |
|---|---|---|
| NFR-020 | Application modules shall have clear responsibilities. | Implemented |
| NFR-021 | Infrastructure dependencies shall be abstracted behind explicit interfaces where appropriate. | Implemented |
| NFR-022 | Important business workflows shall be independently testable. | Implemented |
| NFR-023 | Static type checking and linting shall be part of development verification. | Implemented |
| NFR-024 | Database schema shall be maintained through migration history. | Implemented |

### 4.4 Performance and Resource Management

| ID | Requirement | Status |
|---|---|---|
| NFR-030 | Blocking PDF extraction shall not execute directly on the asynchronous event loop. | Implemented |
| NFR-031 | File processing shall enforce configurable resource and execution limits. | Partial; PDF, DOCX, XLSX, TXT, and CSV use child processes with Linux CI evidence; production enforcement is unverified. |
| NFR-032 | Large workloads shall support background processing. | Implemented through the PostgreSQL-backed processing worker |
| NFR-033 | Database transactions shall not remain open during long-running file extraction. | Implemented in PDF, DOCX, and XLSX asset processing workflows |
| NFR-034 | Ordinary API request bodies shall be bounded before application parsing. | Implemented; 1 MiB default, configurable up to 16 MiB |
| NFR-035 | Upload request bodies shall be bounded before multipart parsing while allowing configured file bytes plus bounded multipart overhead. | Implemented in ASGI middleware; parser and per-file validation limits remain separate. Bodies that stall or trickle are refused |

### 4.5 Testability

| ID | Requirement | Status |
|---|---|---|
| NFR-040 | Core services shall have automated unit tests. | Implemented |
| NFR-041 | Critical workflows shall have integration tests. | Implemented |
| NFR-042 | API error behavior shall have automated tests. | Implemented |
| NFR-043 | Database migrations shall be checked for model consistency. | Implemented |
| NFR-044 | Production startup shall reject missing/placeholder signing secrets, wildcard hosts, debug mode, and non-persistent local storage paths. | Implemented for the supported Compose deployment |
| NFR-045 | PostgreSQL, Redis, uploaded originals, and generated artifacts shall use persistent storage and private service networking by default. | Implemented in the Compose deployment; host ports for PostgreSQL and Redis bind to loopback only |
| NFR-046 | API liveness/readiness shall be distinct from database-backed worker health. | Implemented; `/health/live`, `/health/ready`, and `/health/workers` have separate contracts |
| NFR-047 | Database backups shall be verifiable and restorable without overwriting the selected live database. | Implemented by the operator backup command; restore requires a new `forgestruct_restore_` target |

## 5. Current Implementation Scope

The current implementation provides:

- Backend application foundation.
- PostgreSQL persistence and migrations.
- File staging and registration infrastructure.
- Local storage abstraction.
- Durable registration worker foundations.
- Content-based format detection.
- PDF metadata and text extraction.
- Persistent PDF extraction results and page content.
- PDF processing API.
- DOCX text extraction with persistent results and processing APIs.
- XLSX workbook, worksheet, cell, formula, and stored-cache extraction with persistent results and processing APIs.
- CSV and plain-text extraction with bounded processing and paginated results.
- The M6 deterministic transformation engine with project-scoped operation lifecycle and bounded output validation.
- M9 authenticated PostgreSQL full-text search over supported extraction results and filenames, with bounded pagination and source provenance.
- M8 optional AI analysis with project-level admission limits; AI remains nonessential to deterministic file processing.
- Docker Compose deployment foundation with a same-origin Nginx/SPA entry point, private PostgreSQL/Redis networking, persistent file volumes, explicit migrations, and separate registration/processing workers.
- Production configuration validation, worker availability diagnostics, operator-driven storage reconciliation, and PostgreSQL backup/restore commands; operational limitations are recorded in the M11 runbook.

The current implementation does not yet provide:

- OCR or scanned-document recognition.
- Extraction adapters for formats beyond the currently supported PDF, DOCX, XLSX, CSV, and TXT set.
- Generic document analysis.
- Vector search, semantic retrieval, and hybrid retrieval.
- General-purpose background document processing.
- General user self-registration, password recovery, and a production identity provider.
- Kernel-enforced CPU, memory, and file-access limits for parsing outside Linux.
- Automated staging retention, a managed certificate lifecycle, and a multi-host/managed-database deployment profile.

### Sprint 9 delivered scope and boundaries

- Users are provisioned by a one-time owner bootstrap command; login uses Argon2id password verification and signed HS256 access tokens with issuer and expiry validation.
- Workspace roles are `owner`, `admin`, `member`, and `viewer`. Owners/admins manage memberships; viewers have read-only access. Missing and cross-tenant resource IDs produce the same safe 404 response.
- All currently exposed tenant-owned project, file, registration, processing-operation, and extraction routes require membership-based authorization. This does not claim that future routes are protected automatically; route reviews and tests remain required.
- `/health/live` does not query dependencies. `/health/ready` checks PostgreSQL, Redis, and local storage availability with bounded timeouts. `/health/metrics` is authenticated and returns global aggregates only: the complete unfinished backlog and 30-day throughput.
- PDF parsing occurs in a spawned child process. Input size, page count, extracted-text output size, and wall-clock duration have configurable limits. Timeouts trigger bounded termination attempts; a surviving child remains owned by a reaper until confirmed exit.
- DOCX, XLSX, CSV, and TXT parsing also runs in bounded child processes. On Linux, the kernel enforces CPU, memory, and file-access limits for every parser. On Windows and macOS, it does not.
- Exact environment variables, bootstrap, worker commands, endpoint usage, retry diagnostics, and operational limits are documented in `docs/OPERATIONS.md`.

## 6. Verification Baseline

The authoritative current development verification results—including the full test and Windows-specific skip counts, repository-wide and edited-file formatting checks, mypy, and read-only Alembic checks—are maintained in the README's [Current verification](../README.md#current-verification) table. Historical counts are not repeated here as current results. This development verification is not a claim of production certification.

## 7. Requirement Governance

Requirements may change as implementation reveals new constraints or better designs.

Changes to requirement scope should:

1. Preserve stable requirement identifiers where possible.
2. Update implementation status honestly.
3. Keep planned capabilities distinct from delivered functionality.
4. Record significant architectural decisions.
5. Update tests and related documentation when behavior changes.
