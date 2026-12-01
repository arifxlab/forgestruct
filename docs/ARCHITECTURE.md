# ForgeStruct — System Architecture

**Document:** System Architecture
**Version:** 0.2
**Status:** Active — Evolving
**Last Updated:** 2026-12-01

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

A component appearing in an architecture diagram does not imply that it is already implemented.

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
        REGISTRATION["Registration Operations"]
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
        WORKER["Background Workers"]
        STAGING["Durable Staging"]
        STORAGE["Permanent Storage"]
    end

    WEB --> API
    DESKTOP --> API

    API --> AUTH
    API --> PROJECTS
    API --> FILES
    API --> REGISTRATION
    API --> JOBS

    PROJECTS --> DB
    REGISTRATION --> DB
    REGISTRATION --> STAGING
    REGISTRATION --> STORAGE
    FILES --> DB
    FILES --> STORAGE
    JOBS --> DB
    JOBS --> REDIS

    WORKER --> DB
    WORKER --> STAGING
    WORKER --> STORAGE
    WORKER --> ORCHESTRATOR

    API --> ORCHESTRATOR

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

This diagram describes the intended logical architecture, not a requirement to deploy every component separately.

The durable registration worker and staging components represent the designed architecture. They are not yet implemented as an operational workflow.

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

### 5.2 Application Layer

Responsibilities:

- Coordinate use cases.
- Enforce application workflows.
- Manage transactions.
- Coordinate repositories and services.
- Initiate processing jobs.
- Apply authorization rules.

Application services represent operations such as registering files, creating projects, and requesting analysis.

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

The registration-operation schema provides durable state representation, but does not by itself provide a working recovery worker or complete registration workflow.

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

Workers must be able to discover unfinished operations from PostgreSQL.

## 9. Background Processing

**Intended technology:** Celery and Redis.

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

The database remains authoritative for durable job and operation state.

### 9.1 Durable Registration Recovery

File registration requires stronger recovery guarantees than ordinary best-effort task retries.

The designed recovery architecture uses PostgreSQL as its source of truth.

A recovery worker will periodically discover unfinished registration operations directly from the database.

Redis and Celery may accelerate execution, but correctness must not depend on a queued message remaining available.

The worker must be able to recover after:

- Process termination.
- Machine restart.
- Duplicate task delivery.
- Worker lease expiration.
- Temporary storage unavailability.
- Temporary database connectivity failures.
- Ambiguous transaction outcomes.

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

If the update affects zero rows, the worker is stale and must not finalize the operation.

Lease expiry permits another worker to reclaim the operation with a higher generation. It does not automatically mean that the operation has failed.

PostgreSQL time is authoritative for lease-expiration decisions.

Leases may be renewed during long-running work.

Fencing protects database state from stale workers. Deterministic storage keys and idempotent storage operations protect storage side effects.

### 9.3 Retry and Failure Policy

The designed registration lifecycle distinguishes:

- **Transient failures:** temporary storage or database unavailability.
- **Ambiguous outcomes:** the operation may have succeeded even though confirmation was lost.
- **Permanent failures:** definitive validation or unsupported-operation failures.
- **Integrity failures:** mismatched content or unexpected existing objects.
- **Operational failures:** missing staging data, permissions problems, or cleanup failures.

Recoverable failures should enter a scheduled retry state.

Integrity uncertainty should require investigation rather than an unsafe automatic retry.

After the configured automatic-attempt limit, an operation should enter `NEEDS_ATTENTION` rather than being silently discarded.

The initial proposed operational defaults are:

| Setting | Proposed value |
|---|---:|
| Maximum automatic claims | 8 |
| Initial retry delay | 5 seconds |
| Backoff multiplier | 2 |
| Maximum retry delay | 15 minutes |
| Retry jitter | ±20% |
| Lease duration | 2 minutes |
| Lease renewal interval | 30 seconds |

These are design defaults, not currently operational worker configuration.

## 10. Storage Architecture

File storage is accessed through defined abstractions so application services remain independent of the underlying storage provider.

### 10.1 Storage Interface

The `StorageBackend` structural protocol defines the current storage operations:

- `store(source, storage_key)` — atomically persist a file under an application-generated key.
- `delete(storage_key)` — remove a stored object.
- `exists(storage_key)` — check whether an object exists.

The storage contract requires implementations to publish complete objects atomically.

A failed store operation must not publish a new object or modify an existing object at the requested key.

Application services should depend on this protocol rather than concrete storage implementations.

**Future extension:**

Durable registration requires storage content verification, including actual size and SHA-256 digest.

The storage abstraction must be extended with an explicit inspection or verification capability before the durable worker relies on it.

The existing three-method protocol does not yet provide this complete capability.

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

The staging service enforces the configured size limit incrementally while consuming asynchronous byte chunks.

It does not rely on a declared `Content-Length` value.

### 10.5 File Staging

The current file staging service provides an ephemeral acquisition boundary before persistent storage and database registration.

Its responsibilities include:

- Create a temporary staging file.
- Consume asynchronous byte chunks without loading the entire upload into memory.
- Enforce the configured maximum size while streaming.
- Calculate a SHA-256 digest incrementally.
- Record the final size and digest.
- Flush and synchronize the staged file.
- Remove the temporary file when the staging context exits, including failure paths.

This staging mechanism is temporary and scoped to the current staging workflow.

It is not durable across process termination and must not be treated as the durable staging subsystem required by the future registration recovery architecture.

The staging service does not expose an HTTP upload endpoint.

API-level request handling, authentication, authorization, and upload orchestration remain separate implementation work.

### 10.6 Durable Registration Architecture

**Status: Database model and schema implemented; processing workflow designed but not implemented.**

The durable registration architecture separates three concepts:

- `FileRegistrationOperation` — durable intent and execution state.
- `FileAsset` — successfully registered file metadata.
- `IngestionBatch` — grouping and lifecycle of accepted file registrations.

PostgreSQL is authoritative for registration-operation state.

The operation record must exist before asynchronous processing begins.

#### 10.6.1 Registration Operation Model

The implemented `FileRegistrationOperation` model records:

- Operation UUID.
- Project ID.
- Optional ingestion-batch ID.
- Registration status.
- Storage backend and deterministic storage key.
- Durable staging key.
- Original filename and extension.
- Declared media type.
- File size and SHA-256 digest.
- Attempt count.
- Lease generation.
- Lease owner and expiration.
- Next retry time.
- Idempotency key.
- Request fingerprint.
- Last error and error code.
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

#### 10.6.2 Registration State Machine

The database model supports six states:

| State | Meaning |
|---|---|
| `PENDING` | Durable registration intent accepted and awaiting processing. |
| `PROCESSING` | A worker currently owns the operation lease. |
| `RETRY_WAIT` | A recoverable failure occurred and retry is scheduled. |
| `COMPLETED` | Permanent object verified and FileAsset committed. |
| `FAILED` | Definitive permanent failure with no retained permanent object or FileAsset. |
| `NEEDS_ATTENTION` | Integrity or recovery uncertainty requires investigation. |

Designed transitions:

```mermaid
stateDiagram-v2
    [*] --> PENDING

    PENDING --> PROCESSING
    RETRY_WAIT --> PROCESSING

    PROCESSING --> COMPLETED
    PROCESSING --> RETRY_WAIT
    PROCESSING --> FAILED
    PROCESSING --> NEEDS_ATTENTION

    NEEDS_ATTENTION --> PENDING: Authorized repair and requeue

    COMPLETED --> [*]
    FAILED --> [*]
```

Lease reclamation is a new processing claim with a higher fencing generation, not a separate business status.

`COMPLETED` and `FAILED` are terminal states.

A failed terminal operation is not silently reopened. A new attempt after terminal failure requires a new registration operation.

`NEEDS_ATTENTION` must not be automatically reset without an explicit recovery decision.

#### 10.6.3 Idempotent Admission

Registration admission must accept an idempotency key scoped to a project.

The intended behavior is:

- Same project and same key with the same request fingerprint: return the existing operation.
- Same project and same key with a different fingerprint: return a conflict.
- Same key in different projects: independent operations are allowed.

The request fingerprint identifies the logical registration request and its content.

The unique database constraint prevents concurrent admissions from creating duplicate operations for the same project and key.

The admission transaction must lock and validate the target project.

A project must be `ACTIVE` when a registration intent is accepted.

Once accepted, an operation may finish even if the project is archived later. Archiving prevents new registration admission; it does not invalidate previously accepted work.

#### 10.6.4 Deterministic Storage Publication

Each registration operation receives an immutable, deterministic storage key.

Workers must never overwrite an existing permanent object.

The designed publication behavior is:

1. If no object exists, publish the staged content.
2. If an object exists and its actual size and SHA-256 match the operation, treat publication as successful.
3. If an object exists with different content, treat it as an integrity conflict.
4. If object integrity cannot be determined, retry safely or enter `NEEDS_ATTENTION`.

Storage verification must inspect actual content rather than trusting metadata supplied by the caller.

#### 10.6.5 Database Finalization

After permanent storage publication and verification, the worker creates the `FileAsset` record and marks the registration operation `COMPLETED` in the same PostgreSQL transaction.

The operation must not become `COMPLETED` unless its corresponding asset is committed.

A unique operation reference on `FileAsset` prevents multiple assets from being associated with the same registration operation.

The database transaction does not include the filesystem operation. Recovery must therefore handle failures between publication and database finalization.

#### 10.6.6 Ambiguous Commit Recovery

A worker can lose its database connection after PostgreSQL commits but before the worker receives confirmation.

The worker must not interpret a missing acknowledgement as proof that the transaction failed.

In particular, it must not blindly delete a published object after an ambiguous finalization outcome.

Recovery must inspect authoritative database state:

- If the operation is `COMPLETED`, treat registration as successful.
- If it remains `PROCESSING` and its lease expires, reclaim it with a higher generation.
- If the permanent object exists and matches the expected content, finalize the database state.
- If the object is missing but durable staging is available, publish it again.
- If the object exists with unexpected content, enter `NEEDS_ATTENTION`.

This avoids treating uncertain commit outcomes as ordinary failures.

#### 10.6.7 Durable Staging

The future durable staging subsystem is separate from the current ephemeral staging service.

Its proposed layout is:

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

Responsibilities:

- Write incomplete uploads under `incoming`.
- Enforce upload limits while streaming.
- Flush and synchronize completed content.
- Atomically rename completed uploads into `ready`.
- Keep staging and permanent storage roots logically separate.
- Preserve ready content while a nonterminal registration operation references it.
- Support idempotent cleanup.

The incoming-to-ready rename requires both directories to reside on the same filesystem.

Durable staging and permanent storage do not need to share a filesystem.

A committed registration operation referencing a staging key represents the durable claim on that staged content. A separate staging database record is not required by the initial design.

Incomplete uploads that have not been admitted do not have registration-operation records. A staging janitor must remove abandoned partial uploads only after a conservative expiration period.

Cleanup of ready staging content must coordinate with registration admission.

The proposed mechanism uses a PostgreSQL transaction-scoped advisory lock keyed by staging identity. Admission and cleanup must use the same locking convention so cleanup cannot remove content concurrently being admitted.

Nonterminal registration operations protect their staging objects.

Completed or failed operations with leftover staging files may be cleaned up asynchronously.

A missing staging object referenced by an unfinished operation is a recovery condition, not permission to silently discard the operation.

Cleanup failure must remain observable and retryable. It must never reverse a successfully completed registration.

Filesystem synchronization improves durability but does not guarantee survival under every hardware, filesystem, or operating-system failure.

### 10.7 Current File Registration Implementation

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

The current implementation therefore uses best-effort compensation: if registration fails after storage succeeds, it attempts to delete the newly stored object.

This is not a guarantee of atomic consistency across the database and storage systems.

In particular, an ambiguous database commit outcome can make it impossible for the service to know whether the database transaction committed before compensation runs.

A successful database commit followed by a lost commit acknowledgement could therefore leave a database record whose object was deleted during compensation.

Cleanup can also fail, leaving an orphaned storage object.

The current service is a transitional implementation. The durable operation architecture in Section 10.6 is intended to replace blind compensation as the foundation for recoverable registration.

The durable worker, durable staging, idempotent admission workflow, and reconciliation process are not implemented yet.

### 10.8 Future Storage Implementations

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

Registration operations must also enforce:

- Project ownership and authorization at the API boundary.
- Project state validation during admission.
- Project-scoped idempotency.
- Immutable storage-key assignment.
- Lease-generation fencing.
- No-overwrite storage behavior.
- Explicit handling of integrity conflicts.

Service-layer project validation is not a substitute for authentication or API-level resource authorization.

## 14. Observability

The platform should produce structured operational information.

Initial observability capabilities include:

- Structured application logs.
- Processing job identifiers.
- Correlation identifiers.
- Stage-level duration.
- Failure categories.
- Worker health.
- Storage errors.
- Provider errors.

Durable registration observability should additionally include:

- Registration operation ID.
- Operation state transitions.
- Attempt count.
- Lease generation.
- Lease ownership and expiration.
- Retry scheduling.
- Error classification.
- Reconciliation outcomes.
- Staging cleanup failures.

Sensitive file content, credentials, and API keys must not be written into logs.

## 15. Testing Architecture

Testing operates at several levels.

### Unit Tests

Validate individual domain rules, services, contracts, and adapters.

### Integration Tests

Validate interactions between:

- Backend and PostgreSQL.
- Backend and Redis.
- Workers and job state.
- Adapters and engine orchestration.
- Storage and application services.

Database integration tests must verify database-enforced constraints, not only application-level validation.

Durable registration integration tests must eventually verify transaction boundaries, concurrent admission, lease ownership, fencing, and recovery.

### End-to-End Tests

Validate complete user workflows.

### Adapter Conformance Tests

Ensure each adapter satisfies its declared contracts and expected failure behavior.

### Security and Resource Tests

Evaluate malicious inputs, oversized files, archive expansion, timeouts, and resource consumption.

### Recovery and Failure-Injection Tests

The durable registration implementation must eventually test:

- Worker termination during publication.
- Worker termination during finalization.
- Lease expiration and reclaim.
- Stale worker fencing.
- Duplicate delivery.
- Concurrent idempotent admission.
- Same idempotency key with conflicting content.
- Ambiguous database commit acknowledgement.
- Existing object with matching content.
- Existing object with mismatched content.
- Missing durable staging content.
- Storage unavailability.
- Cleanup failure after successful registration.

These are future test requirements, not claims of currently implemented recovery coverage.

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
- Durable registration workers and reconciliation.
- Staging lifecycle management.
- Operational repair and recovery tooling.

These are architectural extension points, not commitments to implement them immediately.

## 19. Architecture Status

**Document status:** Active — Evolving.

**Current implementation milestone:** M2 — File Management Foundation.

**Current engineering focus:** Sprint 5A — Durable File Registration Database Foundation.

### Implemented Foundations

- Modular FastAPI backend foundation.
- Structured logging and request tracing.
- Standardized API error handling.
- Initial PostgreSQL domain schema.
- SQLAlchemy models and Alembic migrations.
- Local storage abstraction and implementation.
- Ephemeral asynchronous file staging.
- Staged-file verification.
- Existing best-effort file registration service.
- Durable `FileRegistrationOperation` database model.
- Six-state registration status model.
- Database constraints for registration invariants.
- Project-scoped idempotency uniqueness.
- FileAsset-to-registration-operation relationship.

### Designed but Not Yet Implemented

- Durable staging subsystem.
- Registration admission service using idempotency keys.
- Registration worker and lease claiming.
- Lease renewal and fencing enforcement.
- Idempotent content-aware storage publication.
- Atomic database finalization of FileAsset and operation state.
- Automatic retry scheduling.
- Ambiguous-commit recovery.
- Staging janitor and safe cleanup coordination.
- Automated storage/database reconciliation.

### Current Status

The database foundation for durable registration has been implemented and migrated.

The state model and recovery architecture have been defined, but the complete durable registration workflow is still future implementation work.

The existing registration service retains its best-effort compensation behavior until the durable workflow replaces it.

Significant architectural changes must be recorded as architectural decision records under `docs/decisions/`.
