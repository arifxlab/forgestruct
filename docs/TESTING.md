# ForgeStruct — System Architecture

**Document:** System Architecture
**Version:** 0.3
**Status:** Active — Evolving
**Last Updated:** 2026-12-02

---

## 1. Purpose

This document defines the technical architecture of ForgeStruct.

It establishes the responsibilities, boundaries, communication patterns, implementation constraints, and architectural direction of the platform.

The architecture must support:

- Multiple file formats.
- Modular processing capabilities.
- Local and cloud execution.
- Optional AI-assisted analysis.
- Controlled transformations.
- Independent verification.
- Future desktop and web clients.
- Reliable file acquisition, registration, and recovery.

The initial implementation uses a modular monolith rather than distributed microservices.

This document distinguishes between:

- **Implemented:** capabilities present in the current codebase.
- **Designed:** architectural decisions and contracts established for future implementation.
- **Planned:** capabilities that remain future implementation work.

A component appearing in an architecture diagram does not imply that it is operational or deployed.

## 2. Architectural Principles

### 2.1 Modular Monolith

The initial backend runs as one deployable application with clearly separated internal modules.

Modules communicate through explicit interfaces and contracts.

Internal module boundaries must not depend on deployment boundaries.

Services can be extracted later if measured operational requirements justify doing so.

### 2.2 Contract-First Design

Communication between application layers must use explicit, validated contracts.

Pydantic models define API and processing boundaries.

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

### 2.8 Durable State and Recoverability

Durable application state must be stored in PostgreSQL.

Background processing must tolerate worker interruption, duplicate delivery, and uncertain execution outcomes.

Redis may accelerate scheduling and coordination, but must not become the authoritative source of durable operation state.

### 2.9 Explicit Cross-System Consistency

PostgreSQL and filesystem or object storage cannot participate in one ordinary atomic transaction.

Operations spanning these systems must use explicit consistency and recovery mechanisms.

The architecture must not describe best-effort compensation as atomic consistency.

## 3. High-Level System Architecture

ForgeStruct consists of five major architectural areas:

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
        ADMISSION["Registration Admission"]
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

    subgraph Infrastructure["Infrastructure"]
        DB["PostgreSQL"]
        REDIS["Redis"]
        WORKER["Registration Worker"]
        STAGING["Durable Staging"]
        STORAGE["Permanent Storage"]
    end

    WEB --> API
    DESKTOP --> API

    API --> AUTH
    API --> PROJECTS
    API --> FILES
    API --> ADMISSION

    PROJECTS --> DB
    FILES --> DB
    ADMISSION --> DB
    ADMISSION --> STAGING

    WORKER --> DB
    WORKER --> STAGING
    WORKER --> STORAGE

    API --> ORCHESTRATOR
    WORKER -. future processing integration .-> ORCHESTRATOR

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
```

This diagram describes the logical architecture. It does not imply that all components are implemented, deployed, or connected.

The durable registration workflow is implemented as application services and a worker execution component. The worker currently exposes a `run_once()` method; a continuously running worker process and scheduling integration remain future work.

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

The backend follows a layered architecture.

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

The complete authenticated file-management API is not yet implemented.

### 5.2 Application Layer

Responsibilities:

- Coordinate use cases.
- Enforce application workflows.
- Manage transactions.
- Coordinate repositories and services.
- Initiate processing jobs.
- Apply authorization rules.

Application services represent operations such as registering files, creating projects, and requesting analysis.

The current durable registration admission and worker services belong to this layer.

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

The PDF intelligence implementation is a future product milestone; this architecture does not claim that PDF extraction is already available.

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

PostgreSQL is the primary relational database and the authoritative source of durable application state.

It stores or is intended to store:

- User and authorization records.
- Workspaces and projects.
- File metadata.
- Ingestion batches.
- File registration operations.
- Processing jobs.
- Analysis results.
- Transformation plans.
- Artifact metadata.
- Processing history.

Large binary files should not be stored directly in relational records by default.

**Current implementation:**

The initial domain schema includes:

- Workspaces.
- Projects.
- Ingestion batches.
- File assets.
- File registration operations.

The registration-operation schema and lifecycle services provide a durable registration foundation.

### 8.2 SQLAlchemy

SQLAlchemy 2 provides database interaction.

Repositories and application services isolate persistence operations from business logic.

The backend uses asynchronous SQLAlchemy sessions for database operations.

### 8.3 Alembic

Alembic manages schema migrations.

Database schema changes must be version-controlled.

Migrations must be reviewed and tested against the supported database environment.

### 8.4 Redis

Redis initially supports:

- Background job brokering.
- Job coordination.
- Selected caching use cases.
- Temporary coordination data.

Redis must not become the authoritative store for durable application records.

**Architectural rule:** Losing Redis must not make accepted durable registration operations undiscoverable or permanently unrecoverable.

The registration worker claims work directly from PostgreSQL. Redis and Celery are not correctness dependencies for this worker implementation.

## 9. Background Processing

**Intended general processing technology:** Celery and Redis.

File processing can be resource-intensive and should not block HTTP request handling.

The broader platform is intended to accept eligible processing requests and create durable job records. Workers will execute processing workflows.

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

The database remains authoritative for durable job and operation state.

### 9.1 Durable Registration Recovery

**Status: Core registration workflow implemented; automated reconciliation remains outstanding.**

File registration requires stronger recovery guarantees than ordinary best-effort task retries.

The implemented registration architecture uses PostgreSQL as its source of truth.

A worker can claim eligible registration operations directly from PostgreSQL.

Redis and Celery may accelerate future execution, but correctness does not depend on a queued message remaining available.

The implemented worker supports:

- Claiming pending operations.
- Claiming due retry operations.
- Reclaiming expired processing leases.
- Verifying staged content.
- Publishing or reusing permanent storage objects.
- Completing registration.
- Classifying failures.
- Scheduling retries.
- Moving operations requiring intervention to `NEEDS_ATTENTION`.

The worker currently exposes `FileRegistrationWorker.run_once()`.

A continuously running recovery process, deployment-level scheduling, automated reconciliation loops, and operational repair tooling remain future work.

### 9.2 Worker Claiming and Fencing

Workers claim eligible operations through database transactions using row locking and `SELECT ... FOR UPDATE SKIP LOCKED`.

A successful claim:

1. Locks an eligible operation.
2. Increments its `lease_generation`.
3. Assigns a `lease_owner`.
4. Sets `lease_expires_at`.
5. Increments `attempt_count`.
6. Commits the claim.

Every subsequent state-changing database operation must be conditioned on:

- Operation ID.
- Current lease generation.
- `PROCESSING` status.
- Valid lease ownership and expiration where required.

If a fenced update affects zero rows, the worker is stale and must not finalize the operation.

Lease expiry permits another worker to reclaim the operation with a higher generation. It does not automatically mean that the operation has failed.

PostgreSQL time is authoritative for lease-expiration decisions.

The implemented worker supports lease renewal. Its heartbeat renews the lease through a separate database session.

Fencing protects database state from stale workers. Deterministic storage keys and idempotent storage operations protect storage side effects.

### 9.3 Retry and Failure Policy

The implemented registration lifecycle distinguishes:

- **Transient failures:** recoverable failures that may succeed on retry.
- **Permanent failures:** definitive failures that should not be retried automatically.
- **Integrity failures:** content mismatches or unexpected storage state.
- **Operational uncertainty:** conditions requiring investigation, including missing staging content.

Retryable failures enter `RETRY_WAIT`.

Permanent failures enter `FAILED`.

Integrity or recovery conditions requiring intervention enter `NEEDS_ATTENTION`.

The configured registration defaults are:

| Setting | Configured value |
|---|---:|
| Maximum automatic claims | 8 |
| Initial retry delay | 5 seconds |
| Backoff multiplier | 2 |
| Maximum retry delay | 15 minutes |
| Retry jitter | ±20% |
| Lease duration | 120 seconds |
| Lease renewal interval | 30 seconds |

After the configured attempt limit, an operation requiring further intervention enters `NEEDS_ATTENTION`.

These values are implemented configuration defaults, not merely proposed design values.

### 9.4 Worker Execution Boundaries

The current worker executes one registration operation per `run_once()` invocation.

The implementation does not yet provide:

- A continuously running daemon.
- A scheduled polling service.
- Celery task integration for registration.
- Deployment orchestration.
- Automatic staging cleanup.
- Automated storage/database reconciliation.

These are separate operational capabilities and must not be assumed from the existence of the worker service.

## 10. Storage Architecture

File storage is accessed through defined abstractions so application services remain independent of the underlying storage provider.

### 10.1 Storage Interface

The `StorageBackend` structural protocol defines storage operations, including:

- `store(source, storage_key)` — atomically persist a file under an application-generated key.
- `delete(storage_key)` — remove a stored object.
- `exists(storage_key)` — check whether an object exists.
- `inspect(storage_key)` — inspect actual stored-object metadata, including size and SHA-256 digest.

The storage contract requires implementations to publish complete objects atomically.

A failed store operation must not publish a new object or modify an existing object at the requested key.

Application services should depend on this protocol rather than concrete storage implementations.

Content inspection is implemented and used by durable registration to verify actual permanent object content.

### 10.2 Local Storage Implementation

`LocalStorageBackend` provides the initial filesystem implementation.

Its current behavior includes:

- Uses a configurable storage root through `STORAGE_LOCAL_PATH`.
- Accepts canonical UUID storage keys rather than user-controlled paths.
- Keeps original filenames separate from physical storage keys.
- Rejects source paths that are symbolic links or non-regular files.
- Writes objects to temporary files inside the storage root.
- Flushes and synchronizes completed temporary-file contents.
- Publishes completed objects atomically using a hard link.
- Prevents overwriting an existing storage object.
- Inspects existing objects using `lstat`.
- Rejects symbolic links and non-regular destination objects.
- Calculates actual object size and SHA-256 during inspection.
- Offloads blocking filesystem operations through `asyncio.to_thread`.

Temporary-file cleanup is attempted after storage operations. If cleanup continues to fail after retries, the storage operation can still succeed when the canonical object has already been published.

The remaining temporary artifact is logged and is not exposed as a storage object through the canonical storage-key interface.

The storage root must remain application-controlled.

The current implementation does not attempt to protect against every possible race involving a hostile local process with filesystem access.

### 10.3 Storage Backend Factory

`create_storage_backend(settings)` selects the configured implementation.

Currently supported:

- `local` — creates `LocalStorageBackend`.

The `s3` configuration is recognized but not implemented.

Selecting it raises an explicit `UnsupportedStorageBackendError`.

The application must never silently fall back to local storage when a requested backend is unavailable.

### 10.4 Configuration

Storage and acquisition configuration are managed through application settings:

- `STORAGE_BACKEND` — configured storage provider.
- `STORAGE_LOCAL_PATH` — local storage root.
- `MAX_UPLOAD_SIZE_BYTES` — configurable maximum staged upload size, defaulting to 100 MiB.
- Durable staging configuration — separate staging roots and registration worker settings.

The staging service enforces the configured size limit incrementally while consuming asynchronous byte chunks.

It does not rely on a declared `Content-Length` value.

### 10.5 Ephemeral File Staging

The ephemeral file staging service provides an acquisition boundary before persistent storage and database registration.

Its responsibilities include:

- Create a temporary staging file.
- Consume asynchronous byte chunks without loading the entire upload into memory.
- Enforce the configured maximum size while streaming.
- Calculate a SHA-256 digest incrementally.
- Record the final size and digest.
- Flush and synchronize the staged file.
- Remove the temporary file when the staging context exits, including failure paths.

This staging mechanism is temporary and scoped to the current staging workflow.

It is not durable across process termination.

The ephemeral staging service does not expose an HTTP upload endpoint.

API-level request handling, authentication, authorization, and upload orchestration remain separate implementation work.

### 10.6 Durable Staging

**Status: Implemented.**

The durable staging subsystem is separate from the ephemeral staging service.

Its layout separates incomplete uploads from completed staging objects:

```text
data/
├── staging/
│   ├── incoming/
│   │   └── <staging-key>.part
│   └── ready/
│       └── <staging-key>
└── storage/
    └── <storage-key>
```

Responsibilities include:

- Write incomplete uploads under `incoming`.
- Enforce upload limits while streaming.
- Flush and synchronize completed content.
- Atomically publish completed staging files into `ready`.
- Keep staging and permanent storage roots logically separate.
- Provide safe staging access and cleanup operations.
- Preserve ready content for registration admission and processing.

The incoming-to-ready rename requires both directories to reside on the same filesystem.

Durable staging and permanent storage do not need to share a filesystem.

The durable staging adapter provides the filesystem boundary. Registration admission coordinates staging ownership with PostgreSQL advisory locks.

#### 10.6.1 Staging Ownership

A committed registration operation referencing a staging key represents the durable claim on that staged content.

Registration admission uses a PostgreSQL transaction-scoped advisory lock keyed by staging identity to coordinate access.

The admission service independently verifies the actual staged file size and SHA-256 digest before persisting the registration operation.

The initial implementation does not use a separate staging database record.

#### 10.6.2 Staging Lifecycle Limitations

The durable staging subsystem is implemented, but complete staging lifecycle management is not.

Outstanding capabilities include:

- Automated cleanup of abandoned partial uploads.
- Automated cleanup of ready staging objects after terminal registration.
- A staging janitor.
- A scheduled cleanup process.
- Full lifecycle coordination between cleanup and active uploads.

The staging implementation also has known filesystem limitations:

- Directory-entry synchronization is not implemented.
- Filesystem operations remain exposed to some local-process TOCTOU races.
- Ready-file immutability is contractual rather than enforced against every external process with filesystem permissions.
- Configured roots are resolved at construction; runtime checks do not eliminate every possible pre-existing symlink condition.

These limitations do not invalidate the implemented staging workflow, but they must be considered in production hardening.

### 10.7 Durable Registration Architecture

**Status: Implemented through Sprint 5D.**

The durable registration architecture separates three concepts:

- `FileRegistrationOperation` — durable intent and execution state.
- `FileAsset` — successfully registered file metadata.
- `IngestionBatch` — grouping and lifecycle of accepted file registrations.

PostgreSQL is authoritative for registration-operation state.

The operation record exists before asynchronous worker processing begins.

#### 10.7.1 Registration Operation Model

The implemented `FileRegistrationOperation` model records registration intent and execution state, including:

- Operation identity.
- Project identity.
- Optional ingestion-batch association.
- Registration status.
- Storage backend and storage key.
- Durable staging key.
- Original filename and file metadata.
- Actual file size and SHA-256 digest.
- Attempt count.
- Lease generation.
- Lease owner and expiration.
- Next retry time.
- Idempotency key.
- Request fingerprint.
- Bounded failure information.
- Creation and update timestamps.

The database enforces important invariants, including:

- Project-scoped idempotency-key uniqueness.
- Unique staging keys.
- Unique operation storage locations.
- Nonnegative attempt count, lease generation, and file size.
- Lease fields being present only for `PROCESSING`.
- Retry scheduling being present only for `RETRY_WAIT`.
- Project and ingestion-batch ownership consistency.
- Valid registration status values.
- A nullable, unique `FileAsset.registration_operation_id` relationship.

The nullable operation reference permits existing or unmanaged file assets to remain valid.

One registration operation can be associated with at most one `FileAsset`.

#### 10.7.2 Registration State Machine

The database model supports six states:

| State | Meaning |
|---|---|
| `PENDING` | Durable registration intent accepted and awaiting processing. |
| `PROCESSING` | A worker currently owns the operation lease. |
| `RETRY_WAIT` | A recoverable failure occurred and retry is scheduled. |
| `COMPLETED` | Permanent object verified and FileAsset committed. |
| `FAILED` | Definitive permanent failure. |
| `NEEDS_ATTENTION` | Integrity or recovery uncertainty requires investigation. |

Implemented lifecycle transitions include:

```mermaid
stateDiagram-v2
    [*] --> PENDING

    PENDING --> PROCESSING
    RETRY_WAIT --> PROCESSING

    PROCESSING --> COMPLETED
    PROCESSING --> RETRY_WAIT
    PROCESSING --> FAILED
    PROCESSING --> NEEDS_ATTENTION

    NEEDS_ATTENTION --> PENDING: Authorized recovery decision

    COMPLETED --> [*]
    FAILED --> [*]
```

Lease reclamation is a new processing claim with a higher fencing generation, not a separate business status.

`COMPLETED` and `FAILED` are terminal states.

`NEEDS_ATTENTION` requires an explicit recovery decision before requeueing.

#### 10.7.3 Idempotent Admission

**Status: Implemented.**

Registration admission accepts an idempotency key scoped to a project.

Implemented behavior:

- Same project and same key with the same request fingerprint: return the existing operation.
- Same project and same key with a different fingerprint: reject the conflicting request.
- Same key in different projects: independent operations are allowed.

The request fingerprint identifies the logical registration request and its content.

The database uniqueness constraint protects against duplicate operations for the same project and key.

The admission transaction validates the target project and coordinates staged-content ownership.

A project must be `ACTIVE` when a registration intent is accepted.

Once accepted, an operation may finish even if the project is archived later. Archiving prevents new registration admission; it does not invalidate previously accepted work.

#### 10.7.4 Deterministic Storage Publication

**Status: Implemented.**

Each registration operation receives a deterministic storage key.

Workers must never overwrite an existing permanent object.

The implemented publication behavior includes:

1. If no object exists, publish the staged content.
2. If an object exists and its actual size and SHA-256 match the operation, reuse it.
3. If an object exists with different content, treat it as an integrity failure.
4. If staging content is missing or an integrity condition requires intervention, move the operation to `NEEDS_ATTENTION`.

Storage verification inspects actual content rather than trusting metadata supplied by the caller.

#### 10.7.5 Database Finalization

**Status: Implemented.**

After permanent storage publication and verification, the worker creates the `FileAsset` record and marks the registration operation `COMPLETED` in the same PostgreSQL transaction.

The operation must not become `COMPLETED` unless its corresponding asset is committed.

A unique operation reference on `FileAsset` prevents multiple assets from being associated with the same registration operation.

The database transaction does not include the filesystem operation.

The worker therefore uses deterministic storage identity, content inspection, and idempotent reuse to make retries safer.

#### 10.7.6 Worker Execution and Recovery Boundaries

The current implementation provides:

- PostgreSQL-driven operation claims.
- Lease ownership and renewal.
- Fencing-generation checks.
- Retry and failure transitions.
- Permanent object inspection.
- Matching-object reuse.
- Atomic database finalization.
- A single-operation `run_once()` execution method.

It does not yet provide a complete operational recovery platform.

Specifically, the following remain outstanding:

- Continuous worker daemon or process management.
- Scheduled worker invocation.
- Automated database/storage reconciliation.
- Automated orphan-object detection.
- Automated missing-object detection.
- Staging janitor and cleanup scheduling.
- Operational repair interface and audit workflow.
- Comprehensive process-interruption and ambiguous-commit failure-injection testing.

Idempotent retry behavior and matching-object reuse are safeguards. They must not be described as a complete automated reconciliation system.

### 10.8 Legacy File Registration Path

The existing `register_staged_file` service coordinates project validation, optional ingestion-batch validation, persistent storage, and database registration.

Its current workflow:

1. Validate staged-file metadata and digest.
2. Verify the staged path refers to a regular file and independently calculate its actual size and SHA-256 digest.
3. Validate the target project and, when supplied, its ingestion batch.
4. Store the file using an application-generated storage key.
5. Create and flush the `FileAsset` database record.
6. Commit the database transaction.

Project and ingestion-batch rows are locked during registration to protect the relevant state checks.

The service owns its database transaction and expects a session without an already active transaction.

Filesystem storage and PostgreSQL cannot participate in one atomic transaction.

The current legacy path therefore uses best-effort compensation: if registration fails after storage succeeds, it attempts to delete the newly stored object.

This is not a guarantee of atomic consistency across the database and storage systems.

An ambiguous database commit outcome can make it impossible for the service to know whether the database transaction committed before compensation runs.

Cleanup can also fail, leaving an orphaned storage object.

The durable registration workflow provides a separate recovery-oriented path. The legacy service remains present and must not be assumed to have been removed or converted automatically.

### 10.9 Future Storage Implementations

The abstraction allows additional providers, including S3-compatible object storage, without coupling application services to provider-specific APIs.

New implementations must preserve the storage interface's safety and consistency expectations, including atomic publication, content verification, and no-overwrite behavior.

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

Registration operations also enforce service-level invariants, including:

- Project state validation during admission.
- Project-scoped idempotency.
- Immutable storage-key assignment.
- Lease-generation fencing.
- No-overwrite storage behavior.
- Explicit handling of integrity conflicts.

Service-layer project validation is not a substitute for authentication or API-level resource authorization.

The complete authenticated file-management API and resource-level authorization workflow remain future work.

## 14. Observability

The platform should produce structured operational information.

Implemented foundations include:

- Structured application logging.
- Request tracing and correlation context.
- Standardized error handling.

Durable registration observability should additionally cover:

- Registration operation ID.
- Operation state transitions.
- Attempt count.
- Lease generation.
- Lease ownership and expiration.
- Retry scheduling.
- Error classification.
- Reconciliation outcomes.
- Staging cleanup failures.

The current registration implementation records bounded failure information. A complete reconciliation and staging-cleanup observability workflow remains future work.

Sensitive file content, credentials, and API keys must not be written into logs.

## 15. Testing Architecture

Testing operates at several levels.

### Unit Tests

Validate individual domain rules, services, contracts, and adapters.

### Integration Tests

Validate interactions between:

- Backend and PostgreSQL.
- Backend and Redis where applicable.
- Workers and registration state.
- Adapters and engine orchestration.
- Storage and application services.

Database integration tests must verify database-enforced constraints, not only application-level validation.

Current durable registration integration tests cover basic worker completion, matching-object reuse, and missing staging behavior.

### End-to-End Tests

Validate complete user workflows.

A complete upload-to-intelligence-processing workflow remains future implementation work.

### Adapter Conformance Tests

Ensure each adapter satisfies its declared contracts and expected failure behavior.

### Security and Resource Tests

Evaluate malicious inputs, oversized files, archive expansion, timeouts, and resource consumption.

### Recovery and Failure-Injection Tests

The durable registration implementation still requires expanded testing for:

- Worker termination during publication.
- Worker termination during finalization.
- Full process interruption and restart recovery.
- Lease expiration and reclaim under concurrent workers.
- Stale worker fencing under failure.
- Duplicate delivery.
- Ambiguous database commit acknowledgement.
- Existing object with mismatched content.
- Automated reconciliation.
- Cleanup failure after successful registration.

The current passing test suite must not be interpreted as coverage of every recovery scenario.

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

The presence of a directory in this mapping describes its intended responsibility and does not necessarily indicate that the directory or component has been implemented.

## 17. Architectural Constraints

The following constraints govern implementation:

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
11. No claim of atomic consistency between PostgreSQL and external storage.
12. No blind deletion of a published object after an ambiguous database commit.
13. No worker finalization without validating its current lease generation.
14. No overwriting permanent objects during idempotent publication.
15. No automatic disposal of unfinished operations whose recovery outcome is uncertain.
16. No removal of staging content while a nonterminal operation depends on it.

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
- Continuous worker execution and scheduling.
- Automated storage/database reconciliation.
- Staging lifecycle management.
- Operational repair and recovery tooling.
- Complete authenticated file-management APIs.
- Format-specific intelligence adapters.

These are architectural extension points, not commitments to implement them immediately.

## 19. Architecture Status

**Document status:** Active — Evolving.

**Current implementation milestone:** M2 — File Management Foundation.

**Current implementation:** Sprint 5D — Durable Registration Worker and Completion.

### Implemented Foundations

- Modular FastAPI backend foundation.
- Structured logging and request tracing.
- Standardized API error handling.
- Initial PostgreSQL domain schema.
- SQLAlchemy models and Alembic migrations.
- Local storage abstraction and implementation.
- Permanent storage inspection using actual size and SHA-256.
- Ephemeral asynchronous file staging.
- Durable staging subsystem.
- Staged-file verification.
- Existing best-effort file registration service.
- Durable `FileRegistrationOperation` database model.
- Six-state registration status model.
- Database constraints for registration invariants.
- Project-scoped idempotency uniqueness.
- Registration admission service.
- PostgreSQL advisory-lock coordination for staging ownership.
- Worker claims using PostgreSQL row locking.
- Lease renewal and generation fencing.
- Retry and failure classification.
- Deterministic permanent storage publication and matching-object reuse.
- Atomic database finalization of FileAsset and registration operation.
- Worker `run_once()` execution.
- Unit and integration test coverage for implemented behavior.

### Outstanding Work

- Continuous worker process and scheduling.
- Automated staging janitor.
- Abandoned partial-upload cleanup.
- Ready staging cleanup.
- Automated storage/database reconciliation.
- Full interruption and ambiguous-commit recovery testing.
- Operational repair and recovery tooling.
- Complete authenticated file-management API.
- Content-based format detection.
- PDF intelligence and extraction.
- Additional format adapters.
- GitHub Actions CI and clean-checkout verification.

### Current Status

The Sprint 5 durable registration implementation is complete through the worker and atomic completion lifecycle.

The implementation provides durable staging, admission, worker claims, leases, fencing, retries, storage verification, and atomic registration completion.

It does not yet provide continuous worker scheduling, staging cleanup automation, or a full reconciliation process.

The existing legacy best-effort registration path remains present as a separate implementation.

Sprint 5 closure requires consolidated documentation, final repository verification, and commit/push.

Significant architectural changes must be recorded as architectural decision records under `docs/decisions/`.
