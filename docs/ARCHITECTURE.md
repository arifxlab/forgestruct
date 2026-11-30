# ForgeStruct — System Architecture

**Document:** System Architecture
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document defines the initial technical architecture of ForgeStruct.

It establishes the responsibilities, boundaries, communication patterns, and architectural constraints of the platform.

The architecture must support:

- Multiple file formats.
- Modular processing capabilities.
- Local and cloud execution.
- Optional AI-assisted analysis.
- Controlled transformations.
- Independent verification.
- Future desktop and web clients.

The initial implementation will use a modular monolith rather than distributed microservices.

## 2. Architectural Principles

### 2.1 Modular Monolith

The initial backend will run as one deployable application with clearly separated internal modules.

Modules communicate through explicit interfaces and contracts.

Internal module boundaries must not depend on deployment boundaries.

Services can be extracted later if measured operational requirements justify doing so.

### 2.2 Contract-First Design

Communication between application layers must use explicit, validated contracts.

Pydantic models will define API and processing boundaries.

Internal domain models and persistence models must remain conceptually separate.

### 2.3 Adapter-Based Extensibility

Format-specific processing belongs in adapters.

The core engine must not directly depend on every file-format library.

New formats should be introduced without requiring changes throughout the processing lifecycle.

### 2.4 Local-First Processing

Local processing should remain possible without requiring cloud AI.

The desktop application must not upload user files to a remote service without explicit authorization.

Local and cloud execution should share compatible processing contracts.

### 2.5 Deterministic Core

Classification, extraction, validation, and other deterministic operations should work without AI.

AI can enhance interpretation and recommendations, but must not silently replace deterministic verification.

### 2.6 Non-Destructive Operations

Original files are treated as immutable inputs.

Transformations produce separate artifacts by default.

Overwriting or deleting source files requires explicit authorization and appropriate safeguards.

### 2.7 Observable Processing

Every processing operation should have traceable state, structured errors, timestamps, and relevant execution metadata.

## 3. High-Level System Architecture

ForgeStruct consists of five major architectural areas.

1. Client applications.
2. Application backend.
3. Intelligence engine.
4. Format adapters and processing providers.
5. Infrastructure and persistence.

### 3.1 Logical Architecture

```mermaid
flowchart TB
    subgraph Clients["Client Applications"]
        WEB["Web Application"]
        DESKTOP["Desktop Application"]
    end

    subgraph Application["Application Layer"]
        API["FastAPI"]
        AUTH["Authentication and Authorization"]
        PROJECTS["Project Management"]
        FILES["File Management"]
        JOBS["Job Management"]
    end

    subgraph Engine["Intelligence Engine"]
        ORCHESTRATOR["Processing Orchestrator"]
        CLASSIFY["Classification"]
        EXTRACT["Extraction"]
        ANALYZE["Analysis"]
        RELATE["Relationships"]
        PLAN["Planning"]
        TRANSFORM["Transformation"]
        VERIFY["Verification"]
        REPORT["Reporting"]
    end

    subgraph Adapters["Processing Adapters"]
        CODE["Code Adapters"]
        DOCUMENT["Document Adapters"]
        DATA["Data Adapters"]
        MEDIA["Media Adapters"]
        ARCHIVE["Archive Adapters"]
    end

    subgraph Providers["External and Optional Providers"]
        AI["AI Provider Abstraction"]
        LOCAL["Local Models"]
        CLOUD["Cloud AI Providers"]
    end

    subgraph Infrastructure["Infrastructure"]
        DB["PostgreSQL"]
        REDIS["Redis"]
        WORKER["Background Worker"]
        STORAGE["Storage"]
    end

    WEB --> API
    DESKTOP --> API

    API --> AUTH
    API --> PROJECTS
    API --> FILES
    API --> JOBS

    FILES --> STORAGE
    PROJECTS --> DB
    JOBS --> DB
    JOBS --> REDIS

    API --> ORCHESTRATOR
    WORKER --> ORCHESTRATOR

    ORCHESTRATOR --> CLASSIFY
    CLASSIFY --> EXTRACT
    EXTRACT --> ANALYZE
    ANALYZE --> RELATE
    RELATE --> PLAN
    PLAN --> TRANSFORM
    TRANSFORM --> VERIFY
    VERIFY --> REPORT

    EXTRACT --> Adapters
    ANALYZE --> Adapters
    TRANSFORM --> Adapters
    VERIFY --> Adapters

    ANALYZE --> AI
    PLAN --> AI
    AI --> LOCAL
    AI --> CLOUD
```

This diagram describes logical responsibilities, not a requirement to deploy every component separately.

## 4. Client Applications

### 4.1 Web Application

**Technology:** React and TypeScript.

Responsibilities:

- Present the user interface.
- Manage user interactions.
- Display projects and files.
- Submit processing requests.
- Monitor job status.
- Display findings and reports.
- Present transformation previews.
- Provide artifact downloads.

The web application must not independently implement core file-processing logic.

### 4.2 Desktop Application

**Technology:** Tauri 2 and React.

Initial target: Windows.

Responsibilities:

- Provide native desktop integration.
- Allow secure local file selection.
- Support directory acquisition.
- Present processing workflows.
- Display results and artifacts.
- Integrate with local processing capabilities.

The desktop application must use restricted filesystem permissions.

Local processing must not depend on uploading files to the web backend.

### 4.3 Shared Client Contracts

Client-server communication should use versioned API contracts.

The web and desktop applications should share compatible request and response definitions wherever practical.

## 5. Backend Architecture

**Technology:** Python and FastAPI.

The backend will follow a layered architecture.

### 5.1 API Layer

Responsibilities:

- HTTP routing.
- Request validation.
- Response serialization.
- Authentication dependencies.
- API-level authorization.
- HTTP error mapping.

API routes should remain thin.

They must not contain complex processing or persistence logic.

### 5.2 Application Layer

Responsibilities:

- Coordinate use cases.
- Enforce application workflows.
- Manage transactions.
- Coordinate repositories and services.
- Initiate processing jobs.
- Apply authorization rules.

Application services represent user-facing operations such as registering files, creating projects, and requesting analysis.

### 5.3 Domain Layer

Responsibilities:

- Define business concepts.
- Enforce domain invariants.
- Represent processing states.
- Define core interfaces.
- Describe transformation and verification behavior.

The domain layer should remain independent of FastAPI, SQLAlchemy, Celery, and specific file-processing libraries.

### 5.4 Infrastructure Layer

Responsibilities:

- Database access.
- Storage implementations.
- Redis integration.
- Background task integration.
- External provider communication.
- Logging and observability.

Infrastructure implements interfaces defined by the appropriate application or domain boundaries.

## 6. Intelligence Engine

The engine coordinates the file intelligence lifecycle.

It should not be a collection of unrelated utility functions.

Each stage has a defined responsibility and produces structured output.

### 6.1 Classification

Determines:

- Probable file format.
- Detected media type.
- File characteristics.
- Identification confidence.
- Supported processing capabilities.

File extensions alone must never be treated as authoritative evidence of file content.

### 6.2 Extraction

Extracts meaningful content from supported inputs.

Examples:

- PDF text.
- Document paragraphs.
- Spreadsheet values.
- Source code structures.
- JSON objects.
- CSV records.
- Media metadata.

Extraction should preserve useful source-location information where supported.

### 6.3 Analysis

Examines extracted content to identify:

- Structure.
- Patterns.
- Quality issues.
- Potential inconsistencies.
- Opportunities for improvement.
- Format-specific findings.

Analysis results must identify their origin and confidence where applicable.

### 6.4 Relationships

Identifies relationships between files and internal structures.

Examples:

- Imports between source files.
- References between documents.
- Relationships between datasets.
- Shared identifiers.
- Project dependencies.

Relationships should be evidence-backed rather than inferred without qualification.

### 6.5 Planning

Converts analysis findings into proposed actions.

A transformation plan should describe:

- Target resources.
- Intended changes.
- Expected outputs.
- Preconditions.
- Risks.
- Required permissions.
- Verification criteria.

Planning does not automatically authorize execution.

### 6.6 Transformation

Executes approved operations using appropriate adapters.

Transformations must:

- Validate inputs.
- Respect resource limits.
- Preserve original inputs by default.
- Record generated artifacts.
- Report failures.
- Avoid unauthorized destructive changes.

### 6.7 Verification

Independently evaluates transformation results.

Verification may include:

- Syntax validation.
- Schema validation.
- File readability.
- Structural consistency.
- Hash and integrity checks.
- Format-specific validation.

A successful transformation process does not automatically mean its output is correct.

### 6.8 Reporting

Produces structured summaries of:

- Input resources.
- Processing stages.
- Findings.
- Proposed and executed actions.
- Generated artifacts.
- Verification outcomes.
- Warnings and failures.

## 7. Adapter Architecture

Adapters isolate format-specific implementation details.

An adapter may implement one or more capabilities:

- Identification.
- Extraction.
- Analysis.
- Transformation.
- Verification.

Adapters must declare their capabilities explicitly.

The core engine communicates with adapters through stable interfaces.

### 7.1 Initial Adapter Families

| Family | Initial Candidates |
|---|---|
| Code | Python, Java, JavaScript, TypeScript |
| Documents | PDF, DOCX, TXT, Markdown |
| Data | CSV, JSON, XLSX |
| Media | PNG, JPEG, SVG, WAV, MP3, MP4 |
| Archives | ZIP, TAR, GZIP |

This list is a proposed support roadmap, not a claim that all formats are already implemented.

### 7.2 Adapter Isolation

Format-specific dependencies must remain inside appropriate adapter modules wherever possible.

An adapter must not directly modify unrelated application state.

Adapters should return structured results rather than exposing library-specific objects throughout the engine.

### 7.3 Adapter Failure

The engine must handle:

- Unsupported formats.
- Malformed files.
- Missing dependencies.
- Resource-limit violations.
- Timeouts.
- Parser errors.

Failure in one adapter must not corrupt unrelated processing operations.

## 8. Persistence Architecture

### 8.1 PostgreSQL

PostgreSQL is the primary relational database.

It will store:

- User and authorization records.
- Projects and workspaces.
- File metadata.
- Processing jobs.
- Analysis results.
- Transformation plans.
- Artifact metadata.
- Processing history.

Large binary files should not be stored directly in relational records by default.

### 8.2 SQLAlchemy

SQLAlchemy 2 will provide database interaction.

Repositories will isolate persistence operations from business logic.

### 8.3 Alembic

Alembic will manage schema migrations.

Database schema changes must be version-controlled.

### 8.4 Redis

Redis will initially support:

- Background job brokering.
- Job coordination.
- Selected caching use cases.
- Temporary coordination data.

Redis must not become the authoritative store for durable application records.

## 9. Background Processing

**Technology:** Celery and Redis.

File processing can be resource-intensive and should not block HTTP request handling.

The API will accept eligible processing requests and create durable job records.

Workers will execute processing workflows.

The system should distinguish:

- Job submission.
- Job acceptance.
- Job execution.
- Job completion.
- Job failure.
- Cancellation requests.
- Verification status.

Workers must be designed for retries and duplicate-delivery scenarios.

Operations that may be repeated must use appropriate idempotency safeguards.

The database remains authoritative for durable job state.

## 10. Storage Architecture

File storage is accessed through a defined abstraction so application services
remain independent of the underlying storage provider.

### 10.1 Storage Interface

The `StorageBackend` structural protocol defines the storage operations:

- `store(source, storage_key)` — atomically persist a file under an
  application-generated key.
- `delete(storage_key)` — remove a stored object.
- `exists(storage_key)` — check whether an object exists.

The storage contract requires implementations to publish complete objects
atomically. A failed store operation must not publish a new object or modify
an existing object at the requested key.

Application services should depend on this protocol rather than concrete
storage implementations.

### 10.2 Local Storage Implementation

`LocalStorageBackend` provides the initial filesystem implementation.

Its current behavior includes:

- Uses a configurable storage root through `STORAGE_LOCAL_PATH`.
- Accepts canonical UUID storage keys rather than user-controlled paths.
- Keeps original filenames separate from physical storage keys.
- Rejects source paths that are symbolic links or non-regular files.
- Writes objects to temporary files inside the storage root.
- Flushes and synchronizes completed temporary file contents.
- Publishes completed objects atomically using a hard link.
- Prevents overwriting an existing storage object.
- Inspects existing objects using `lstat`.
- Rejects symbolic links and non-regular destination objects.
- Offloads blocking filesystem operations through `asyncio.to_thread`.

Temporary-file cleanup is attempted after storage operations. If cleanup
continues to fail after retries, the storage operation can still succeed
when the canonical object has already been published. The remaining temporary
artifact is logged and is not exposed as a storage object through the
canonical storage-key interface.

The storage root must remain application-controlled. The current implementation
does not attempt to protect against every possible race involving a hostile
local process with filesystem access.

### 10.3 Storage Backend Factory

`create_storage_backend(settings)` selects the configured implementation.

Currently supported:

- `local` — creates `LocalStorageBackend`.

The `s3` configuration is recognized but not implemented. Selecting it raises
an explicit `UnsupportedStorageBackendError`. The application must never
silently fall back to local storage when a requested backend is unavailable.

### 10.4 Configuration

Storage and acquisition configuration are managed through application settings:

- `STORAGE_BACKEND` — configured storage provider.
- `STORAGE_LOCAL_PATH` — local storage root.
- `MAX_UPLOAD_SIZE_BYTES` — configurable maximum staged upload size,
  defaulting to 100 MiB.

The staging service enforces the configured size limit incrementally while
consuming asynchronous byte chunks. It does not rely on a declared
`Content-Length` value.

### 10.5 File Staging

The file staging service provides a temporary acquisition boundary before
persistent storage and database registration.

Its current responsibilities include:

- Create a temporary staging file.
- Consume asynchronous byte chunks without loading the entire upload into
  memory.
- Enforce the configured maximum size while streaming.
- Calculate a SHA-256 digest incrementally.
- Record the final size and digest.
- Flush and synchronize the staged file.
- Remove the temporary file when the staging context exits, including
  failure paths.

The staging service does not expose an HTTP upload endpoint. API-level
request handling, authentication, authorization, and upload orchestration
remain separate implementation work.

### 10.6 File Registration and Transaction Consistency

The file registration service coordinates project validation, optional
ingestion-batch validation, persistent storage, and database registration.

Its current workflow:

1. Validate the staged-file metadata and digest.
2. Verify the staged path refers to a regular file and independently
   calculate its actual size and SHA-256 digest.
3. Validate the target project and, when supplied, its ingestion batch.
4. Store the file using an application-generated storage key.
5. Create and flush the `FileAsset` database record.
6. Commit the database transaction.

Project and ingestion-batch rows are locked during registration to protect
the relevant state checks. The service owns its database transaction and
expects a session without an already active transaction.

Filesystem storage and PostgreSQL cannot participate in one atomic
transaction. The current implementation therefore uses best-effort
compensation: if registration fails after storage succeeds, it attempts to
delete the newly stored object.

This is not a guarantee of atomic consistency across the database and storage
systems. In particular, an ambiguous database commit outcome can make it
impossible for the service to know whether the database transaction committed
before compensation runs. A successful database commit followed by a lost
commit acknowledgement could therefore leave a database record whose object
was deleted during compensation.

Cleanup can also fail, leaving an orphaned storage object.

Production-grade cross-system consistency requires durable reconciliation
for both orphaned storage objects and database records referencing missing
objects. A durable registration-operation record or transactional outbox
may be needed to support that recovery process. These mechanisms are not
implemented yet.

### 10.7 Future Implementations

The abstraction allows additional providers, including S3-compatible object
storage, without coupling application services to provider-specific APIs.

New implementations must preserve the storage interface's safety and
consistency expectations, including atomic publication and no-overwrite
behavior.

## 11. AI Provider Architecture

AI is an optional capability.

The engine must not depend on a specific AI vendor.

A provider abstraction will support:

- OpenAI.
- Anthropic.
- Local inference providers.

AI integration may support:

- Semantic interpretation.
- Complex document understanding.
- Suggested transformations.
- Natural-language explanations.
- Relationship discovery assistance.

### 11.1 AI Boundaries

- AI output is untrusted input.
- AI-generated transformations require validation.
- AI suggestions do not automatically authorize execution.
- Sensitive files must not be transmitted without authorization.
- Provider-specific logic must not leak throughout the core engine.
- Deterministic verification remains independent of AI.

## 12. Local and Cloud Execution

ForgeStruct will support two execution environments.

### 12.1 Local Execution

The desktop environment should support local file access and processing.

Advantages:

- User-controlled file access.
- Reduced unnecessary data transmission.
- Offline-capable deterministic workflows.
- Direct filesystem integration.

### 12.2 Cloud Execution

The cloud environment supports browser-based workflows and centralized processing.

Responsibilities include:

- API access.
- Project management.
- Storage management.
- Background processing.
- Optional cloud AI.

### 12.3 Shared Contracts

Both execution environments should reuse compatible:

- Processing contracts.
- Adapter interfaces.
- Domain concepts.
- Verification definitions.

However, shared contracts do not require every runtime component to be deployed or executed in the same process.

## 13. Security Architecture

Security must be considered at every processing boundary.

Initial controls include:

- Input validation.
- Authentication and authorization.
- File size restrictions.
- Resource limits.
- Path traversal prevention.
- Safe temporary-file handling.
- Restricted archive extraction.
- Malware and suspicious-content handling evaluation.
- Secret management.
- Controlled external transmission.
- Audit-relevant operation history.

Untrusted files must be treated as potentially hostile.

Parsing and transformation should be isolated appropriately, with stronger process isolation introduced for higher-risk adapters.

## 14. Observability

The platform should produce structured operational information.

Initial observability capabilities:

- Structured application logs.
- Processing job identifiers.
- Correlation identifiers.
- Stage-level duration.
- Failure categories.
- Worker health.
- Storage errors.
- Provider errors.

Sensitive file content, credentials, and API keys must not be written into logs.

## 15. Testing Architecture

Testing will operate at several levels.

### Unit Tests

Validate individual domain rules, services, contracts, and adapters.

### Integration Tests

Validate interactions between:

- Backend and PostgreSQL.
- Backend and Redis.
- Workers and job state.
- Adapters and engine orchestration.
- Storage and application services.

### End-to-End Tests

Validate complete user workflows.

### Adapter Conformance Tests

Ensure each adapter satisfies its declared contracts and expected failure behavior.

### Security and Resource Tests

Evaluate malicious inputs, oversized files, archive expansion, timeouts, and resource consumption.

## 16. Initial Repository Mapping

| Directory | Architectural Responsibility |
|---|---|
| `apps/web/` | Browser application |
| `apps/desktop/` | Tauri desktop application |
| `backend/` | FastAPI and application backend |
| `engine/classification/` | Classification lifecycle |
| `engine/extraction/` | Extraction lifecycle |
| `engine/analysis/` | Analysis lifecycle |
| `engine/relationships/` | Relationship discovery |
| `engine/planning/` | Transformation planning |
| `engine/transformation/` | Transformation execution |
| `engine/verification/` | Output verification |
| `engine/reporting/` | Structured reporting |
| `adapters/` | Format-specific integrations |
| `worker/` | Background execution |
| `packages/contracts/` | Shared processing contracts |
| `packages/shared/` | Reusable internal utilities |
| `infrastructure/` | Infrastructure definitions |
| `tests/` | Automated test suites |
| `docs/` | Product and engineering documentation |

This mapping is an initial responsibility allocation. Module boundaries may be refined as implementation reveals actual dependencies.

## 17. Architectural Constraints

The following constraints govern initial implementation:

1. No premature microservices.
2. No mandatory AI dependency.
3. No direct coupling between the engine and vendor-specific AI APIs.
4. No format-specific processing inside API routes.
5. No uncontrolled filesystem access.
6. No silent destructive transformations.
7. No assumption that file extensions prove file types.
8. No assumption that successful execution proves output correctness.
9. No direct use of Redis as the durable source of application truth.
10. No claim of universal file-format support without tested implementations.

## 18. Future Architectural Evolution

Potential future improvements include:

- Dedicated processing services.
- Sandboxed execution environments.
- Distributed worker pools.
- Plugin distribution and versioning.
- Advanced dependency graphs.
- Event-driven processing.
- Object storage integration.
- Local model orchestration.
- Enterprise access controls.

These are architectural extension points, not commitments to implement them immediately.

---

## 19. Architecture Status

**Current status:** Proposed architecture.

**Implementation status:** Foundation stage.

The architecture will be reviewed and refined as concrete implementation decisions are made.

Significant changes must be recorded as architectural decision records under `docs/decisions/`.
