# ForgeStruct — Data Flow and Processing Lifecycle

**Document:** Data Flow and Processing Lifecycle
**Version:** 0.2
**Status:** Active — Evolving
**Last Updated:** 2026-12-01

---

## 1. Purpose

This document describes how information moves through ForgeStruct, from initial file acquisition to verified output and reporting.

It defines:

- File acquisition.
- Input validation.
- Durable registration and recovery.
- Original-file storage.
- Processing-job creation.
- Classification.
- Extraction.
- Analysis.
- Relationship discovery.
- Transformation planning.
- Approval.
- Transformation execution.
- Independent verification.
- Reporting.
- Failure handling and data lifecycle.

The purpose is to establish a predictable, traceable, secure, and recoverable processing lifecycle.

This document distinguishes between:

- **Implemented:** capabilities present in the current codebase.
- **Designed:** defined architecture and behavior awaiting implementation.
- **Planned:** future capabilities that require additional design or implementation.

A documented workflow does not imply that every component is operational.

## 2. Fundamental Data Flow Principles

### 2.1 Preserve Original Inputs

Original files are immutable processing inputs by default.

Transformations produce new artifacts rather than silently modifying the source.

### 2.2 Validate Before Processing

Untrusted inputs must pass initial validation before expensive processing begins.

Validation must consider both metadata and actual content.

### 2.3 Track Every Processing Stage

Each processing operation must have an identifiable execution context, lifecycle state, and relevant execution metadata.

Registration operations and processing jobs are separate domain concepts and must have separate lifecycle state.

### 2.4 Separate Analysis from Execution

Identifying an issue does not authorize a transformation.

The system must generate an inspectable plan and obtain required approval before executing consequential changes.

### 2.5 Verify Independently

Transformation execution and output verification are separate operations.

Successful execution does not prove that an output satisfies its requirements.

### 2.6 Maintain Provenance

Generated findings and artifacts should be traceable to their source files, processing operations, and relevant adapter versions.

### 2.7 Make Durable Work Recoverable

Once a registration request has been durably accepted, the system must retain enough database state to discover and recover it after worker interruption or machine restart.

PostgreSQL is the authoritative source of durable registration state.

Redis may accelerate scheduling and coordination but must not become the only record of accepted work.

### 2.8 Treat Cross-System Consistency Explicitly

PostgreSQL and filesystem or object storage cannot participate in one ordinary atomic transaction.

Operations spanning these systems require explicit idempotency, reconciliation, and recovery behavior.

Best-effort compensation must not be described as atomic consistency.

## 3. High-Level Processing Lifecycle

The intended end-to-end processing lifecycle is:

```mermaid
flowchart TD
    A["File or Project Acquisition"] --> B["Input Validation"]
    B --> C{"Input Accepted?"}
    C -->|No| X["Reject and Report"]
    C -->|Yes| D["Registration Admission"]
    D --> E["Durable Registration Operation"]
    E --> F["Permanent Storage Publication"]
    F --> G["FileAsset Finalization"]
    G --> H["Create Processing Job"]
    H --> I["Classify File"]
    I --> J{"Supported Format?"}
    J -->|No| U["Unsupported Format Report"]
    J -->|Yes| K["Extract Content"]
    K --> L["Analyze Structure"]
    L --> M["Discover Relationships"]
    M --> N["Generate Findings"]
    N --> O["Create Transformation Plan"]
    O --> P{"Approval Required?"}
    P -->|Yes| Q["Await User Approval"]
    P -->|No| R["Execute Authorized Operation"]
    Q -->|Rejected| S["Record Rejection"]
    Q -->|Approved| R
    R --> T["Generate Output Artifact"]
    T --> V["Verify Output"]
    V --> W["Generate Processing Report"]
    U --> W
    S --> W
    X --> W
```

The diagram describes the intended logical workflow.

The durable registration workflow is not yet fully implemented. Current registration uses the existing staging and registration services described in Sections 4–7.

The actual workflow may skip stages when they are not applicable.

For example, a read-only analysis request does not need to execute a transformation.

## 4. Stage 1 — Acquisition

### Objective

Accept file content from an authorized client and place it in a controlled temporary staging area before persistent storage and registration.

### Possible Sources

- Browser file upload.
- Desktop file selection.
- Directory acquisition.
- Existing managed workspace.
- Future supported external storage integrations.

These are planned acquisition sources. An HTTP upload endpoint and client-facing acquisition APIs are not implemented yet.

### Input Metadata

The acquisition and registration workflow may collect:

- Original filename.
- Relative path when applicable.
- File size.
- Claimed extension.
- Claimed MIME type.
- Source location category.
- Acquisition timestamp.

User-provided metadata must be treated as untrusted.

### Current Ephemeral Staging Implementation

The current file staging service:

1. Creates a temporary staging file.
2. Consumes asynchronous byte chunks incrementally.
3. Enforces `MAX_UPLOAD_SIZE_BYTES` while streaming.
4. Calculates SHA-256 incrementally.
5. Records the final size and digest.
6. Flushes and synchronizes the staged file.
7. Removes the temporary file when its staging context exits.

The staging service does not load the entire upload into memory. It rejects invalid chunk types and oversized uploads.

### Important Limitation

The current staging service is ephemeral.

Its temporary file is scoped to the staging context and is not a durable recovery artifact. It must not be used as the foundation for a registration operation that is expected to survive process termination.

The future durable staging subsystem is a separate component.

### Rules

- Enforce configured upload limits while streaming.
- Do not rely on `Content-Length` as the sole size check.
- Reject invalid input references.
- Avoid trusting filenames as identifiers.
- Prevent path traversal.
- Do not automatically execute uploaded content.
- Preserve directory structure only through controlled logical paths.
- Do not treat temporary staging as permanent storage.

## 5. Stage 2 — Input Validation

### Objective

Determine whether staged input is eligible for registration.

### Current Registration Validation

The existing registration service:

- Validates staged-file size and SHA-256 metadata.
- Independently reads the staged file to verify its actual size and digest.
- Rejects staged paths that are symbolic links or non-regular files.
- Sanitizes the original filename to a basename.
- Validates filename, extension, media-type, and storage-backend metadata.
- Validates that the target project exists and is active.
- Validates that an optional ingestion batch belongs to the target project and is in a writable state.

Project and ingestion-batch rows are locked during the relevant state checks.

### Remaining Validation Work

The current service-layer checks do not implement the complete future validation pipeline.

The following capabilities remain separate work:

- Actual file-format identification.
- Content-based classification.
- Malware scanning and quarantine policy.
- Parser-specific validation.
- Resource limits for extraction and processing.
- API-level authentication and authorization.

### Possible Outcomes

| Result | Meaning |
|---|---|
| Accepted | Eligible for registration |
| Rejected | Input violates a required policy |
| Quarantined | Requires additional inspection |
| Deferred | Temporarily unavailable for processing |

Validation failures should provide structured reasons.

Service-layer project validation does not replace authentication or API-level resource authorization.

## 6. Stage 3 — Durable Registration and Integrity

### Objective

Create a stable logical identity for an accepted file and durably record the intention to register it.

Registration must be recoverable independently of the lifetime of an HTTP request or worker process.

### 6.1 Separate Domain Concepts

The registration architecture separates three concepts:

| Entity | Responsibility |
|---|---|
| `FileRegistrationOperation` | Durable registration intent and execution state |
| `FileAsset` | Successfully registered file metadata |
| `IngestionBatch` | Groups related file registrations |

A registration operation is not itself a successfully registered file.

A `FileAsset` must not be considered successfully registered until permanent storage and database finalization have both been verified.

### 6.2 Durable Registration Operation

The implemented `FileRegistrationOperation` model stores:

- Operation UUID.
- Project ID.
- Optional ingestion-batch ID.
- Registration status.
- Storage backend and storage key.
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

The model and database schema provide the durable state foundation.

The admission service, durable staging workflow, and recovery worker are not yet implemented.

### 6.3 Registration State Machine

The registration lifecycle has six states:

| State | Meaning |
|---|---|
| `PENDING` | Durable registration intent accepted and awaiting processing |
| `PROCESSING` | A worker currently owns the operation lease |
| `RETRY_WAIT` | A recoverable failure occurred and retry is scheduled |
| `COMPLETED` | Permanent object verified and corresponding FileAsset committed |
| `FAILED` | Definitive permanent failure with no retained permanent object or FileAsset |
| `NEEDS_ATTENTION` | Integrity or recovery uncertainty requires investigation |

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

Lease expiration does not introduce another business state.

A new worker can reclaim an expired `PROCESSING` operation with a higher lease generation.

`COMPLETED` and `FAILED` are terminal states.

A failed terminal operation is not silently reopened. A new registration attempt after terminal failure requires a new operation.

`NEEDS_ATTENTION` must not be automatically reset without an explicit recovery decision.

### 6.4 Idempotent Admission

The designed admission workflow uses an idempotency key scoped to a project.

Expected behavior:

- Same project, same key, and same request fingerprint: return the existing operation.
- Same project and same key but a different fingerprint: return a conflict.
- Same key in different projects: independent operations are allowed.

The request fingerprint identifies the logical registration request and its content.

The database enforces uniqueness for `(project_id, idempotency_key)`.

The admission transaction must lock and validate the target project.

A project must be `ACTIVE` when a registration intent is accepted.

Once accepted, an operation may finish even if the project is archived later. Archiving prevents new registration admission; it does not invalidate previously accepted work.

### 6.5 Worker Claims and Fencing

Workers will discover eligible operations from PostgreSQL.

The designed claim operation uses a transaction with row locking and `SELECT ... FOR UPDATE SKIP LOCKED`.

A successful claim:

1. Locks an eligible operation.
2. Increments `lease_generation`.
3. Assigns a `lease_owner`.
4. Sets `lease_expires_at`.
5. Increments `attempt_count`.
6. Commits the claim.

Every subsequent state-changing database operation must verify:

- Operation ID.
- Current lease generation.
- `PROCESSING` status.

An update affecting zero rows means the worker is stale and must not finalize the operation.

Lease expiration allows another worker to reclaim the operation with a higher generation. It does not automatically mean the operation has failed.

PostgreSQL time is authoritative for lease-expiration decisions.

Long-running operations may renew their leases.

Fencing protects database state from stale workers. Deterministic storage keys and idempotent storage publication protect storage side effects.

### 6.6 Permanent Storage Publication

Each registration operation receives an immutable, deterministic storage key.

Workers must never overwrite an existing permanent object.

The designed publication behavior is:

1. If no object exists, publish the staged content.
2. If an object exists and its actual size and SHA-256 match the operation, treat publication as successful.
3. If an object exists with different content, treat it as an integrity conflict.
4. If object integrity cannot be determined, retry safely or enter `NEEDS_ATTENTION`.

Verification must inspect actual content rather than trusting caller-provided metadata.

The current `StorageBackend` protocol exposes `store`, `delete`, and `exists`. It does not yet provide the complete content-inspection capability required by durable registration.

That abstraction must be extended before the durable worker relies on it.

### 6.7 Database Finalization

After permanent storage publication and verification, the worker creates the `FileAsset` record and marks the registration operation `COMPLETED` in the same PostgreSQL transaction.

The operation must not become `COMPLETED` unless its corresponding asset is committed.

The unique `FileAsset.registration_operation_id` relationship prevents multiple assets from being associated with one registration operation.

The database transaction does not include filesystem publication.

Recovery must therefore handle failures between storage publication and database finalization.

### 6.8 Ambiguous Commit Recovery

A worker can lose its database connection after PostgreSQL commits but before receiving confirmation.

A missing acknowledgement is not proof that the transaction failed.

The worker must not blindly delete a published object after an ambiguous finalization outcome.

Recovery must inspect authoritative database state:

- If the operation is `COMPLETED`, treat registration as successful.
- If it remains `PROCESSING`, respect the current lease and reclaim only after expiration.
- If the permanent object exists and matches the expected content, it can be reused for finalization.
- If the permanent object is missing but durable staging remains available, publish it again.
- If the permanent object exists with unexpected content, enter `NEEDS_ATTENTION`.

This avoids treating uncertain commit outcomes as ordinary failures.

### 6.9 Ingestion-Batch Lifecycle

An ingestion batch groups related registration operations.

The following lifecycle policy is proposed and requires implementation:

- New registration intents may be accepted only while a batch is in a writable state.
- Already accepted operations may finish after the batch stops accepting new work.
- A batch must not become `COMPLETED` while accepted registration operations remain unfinished.
- After all accepted operations become terminal, the batch outcome should account for failures rather than silently ignoring them.
- A proposed terminal policy is `COMPLETED` when all registrations succeed and `FAILED` when one or more registrations fail.
- An operation in `NEEDS_ATTENTION` keeps the batch from being treated as successfully completed.

This policy is not yet implemented.

### 6.10 Expected Registration Result

A successfully registered file should have:

- Stable file identifier.
- Project association.
- Optional ingestion-batch association.
- Verified content hash.
- Validated file metadata.
- Permanent storage reference.
- Registration timestamp.
- Lifecycle state.
- Associated registration-operation identity when managed through the durable workflow.

## 7. Stage 4 — Original Storage and Durable Staging

### Objective

Store accepted source files safely while preserving enough information to recover interrupted registrations.

### 7.1 Current Permanent Storage Implementation

Local filesystem storage is accessed through the `StorageBackend` abstraction.

Current storage rules:

- Generate canonical UUID storage keys.
- Do not use raw user filenames as storage paths.
- Reject symbolic links and non-regular source files.
- Write objects to temporary files inside the storage root.
- Flush and synchronize completed temporary-file contents.
- Publish completed objects atomically without overwriting existing objects.
- Inspect existing objects using `lstat`.
- Attempt temporary-file cleanup after storage operations.
- Log persistent temporary-file cleanup failures.
- Fail explicitly when an unsupported storage provider is selected.

The storage root must remain application-controlled.

The implementation does not guarantee protection against hostile local processes racing filesystem operations.

### 7.2 Durable Staging Design

The future durable staging subsystem is separate from the current ephemeral staging service.

Proposed layout:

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

The `incoming` and `ready` directories must reside on the same filesystem for their rename to be atomic.

Durable staging and permanent storage do not need to share a filesystem.

A committed registration operation referencing a staging key represents the durable claim on that staged content. A separate staging database record is not required by the initial design.

### 7.3 Staging Cleanup and Recovery

Incomplete uploads that have not been admitted do not have registration-operation records.

A staging janitor must remove abandoned partial uploads only after a conservative expiration period.

Ready staging content must not be deleted while a nonterminal registration operation depends on it.

Admission and cleanup must coordinate through the same PostgreSQL transaction-scoped advisory lock convention, keyed by staging identity.

This prevents cleanup from deleting content while registration admission is committing its durable reference.

Cleanup rules:

- Nonterminal registration operations protect their staging objects.
- Completed or failed operations with leftover staging files may be cleaned up asynchronously.
- Missing staging content referenced by an unfinished operation is a recovery condition.
- Cleanup must be idempotent and retryable.
- Cleanup failure must remain observable.
- Cleanup failure must never reverse a successfully completed registration.

Filesystem synchronization improves durability but does not guarantee survival under every hardware, filesystem, or operating-system failure.

### 7.4 Storage Categories

- Original inputs.
- Durable staging files.
- Temporary processing files.
- Generated artifacts.
- Quarantined files.

Each category requires an explicit ownership and cleanup policy.

Durable staging lifecycle management and automated storage reconciliation are not yet implemented.

## 8. Stage 5 — Processing Job Creation

### Objective

Create a durable record representing a requested processing operation.

A processing job is separate from a file registration operation.

Registration establishes a managed file asset. Processing jobs operate on registered inputs.

### Job Metadata

- Job identifier.
- Project identifier.
- Input file identifiers.
- Requested operation.
- Processing configuration.
- Requesting user or execution principal.
- Creation timestamp.
- Initial status.
- Correlation identifier.

### Initial Job States

| State | Description |
|---|---|
| `pending` | Created and awaiting execution |
| `queued` | Accepted by the processing queue |
| `running` | Worker is executing the job |
| `awaiting_approval` | Waiting for required authorization |
| `completed` | Processing completed successfully |
| `partially_completed` | Some operations succeeded |
| `failed` | Processing failed |
| `cancelled` | Processing was cancelled |
| `rejected` | Request or operation was rejected |

Job state transitions must be validated.

A terminal state must not silently transition back to an active state.

The processing-job persistence and execution workflow remains future implementation work.

## 9. Stage 6 — File Classification

### Objective

Identify the likely file format and available processing capabilities.

### Classification Evidence

- File signature.
- Content inspection.
- Structural indicators.
- Extension.
- MIME information.
- Adapter identification results.

Evidence must be evaluated rather than blindly trusted.

### Classification Result

The classification result should include:

- Detected format.
- Media type.
- Detection method.
- Confidence or certainty category where meaningful.
- Selected adapter.
- Supported operations.
- Warnings.

### Unsupported Formats

Unsupported files must produce an explicit result.

The system must not pretend to understand an input simply because it has a familiar extension.

## 10. Stage 7 — Content Extraction

### Objective

Extract useful, structured information from supported files.

### Examples

| Format | Extraction Result |
|---|---|
| PDF | Text, page information, metadata |
| DOCX | Paragraphs, tables, document structure |
| CSV | Rows, columns, inferred data characteristics |
| JSON | Object and array structures |
| Python | AST and source locations |
| XLSX | Worksheets, cells, formulas |
| PNG | Image dimensions and metadata |

### Extraction Result Requirements

- Source file identifier.
- Adapter identifier and version.
- Extraction timestamp.
- Extracted content or structured representation.
- Source-location information where available.
- Warnings.
- Failure information.

Extraction must not execute source code or active document content.

## 11. Stage 8 — Structural and Semantic Analysis

### Objective

Understand the extracted representation.

### Structural Analysis

Examples:

- Document hierarchy.
- Code syntax trees.
- Dataset schemas.
- Missing values.
- Spreadsheet formulas.
- File organization.
- Metadata consistency.

### Semantic Analysis

Examples:

- Concept identification.
- Document topic extraction.
- Potential duplicate information.
- Meaning-based relationships.
- Natural-language summaries.

Semantic analysis may use optional AI providers.

AI-derived conclusions must be identified as such.

### Analysis Findings

Each finding should include:

- Finding identifier.
- Source file.
- Finding category.
- Severity.
- Description.
- Evidence.
- Confidence where meaningful.
- Detection method.
- Suggested next action.

## 12. Stage 9 — Relationship Discovery

### Objective

Identify meaningful connections across files and internal structures.

### Relationship Examples

- Python module imports another module.
- Document references another document.
- Spreadsheet sheets share identifiers.
- Multiple files contain related records.
- Project files reference common resources.

### Relationship Model

A relationship should represent:

- Source entity.
- Target entity.
- Relationship type.
- Supporting evidence.
- Detection method.
- Confidence where applicable.

Relationships must distinguish direct evidence from heuristic or AI-generated inference.

## 13. Stage 10 — Transformation Planning

### Objective

Convert analysis results into explicit, reviewable operations.

### Transformation Plan Contents

- Plan identifier.
- Source resources.
- Proposed operations.
- Expected artifacts.
- Preconditions.
- Dependencies.
- Risks.
- Required permissions.
- Verification criteria.
- Estimated resource requirements where available.

### Planning Rules

- Do not modify files during planning.
- Do not treat AI suggestions as authorization.
- Identify conflicting operations.
- Detect unavailable dependencies.
- Explain uncertain assumptions.
- Reject plans that violate system policies.

## 14. Stage 11 — Approval

### Objective

Obtain authorization before executing operations that require user approval.

### Approval Requirements

Approval may be required for:

- Replacing existing files.
- Deleting files.
- Modifying original content.
- External data transmission.
- High-impact bulk transformations.
- Operations outside previously authorized scopes.

### Approval Record

Record:

- Plan identifier.
- Approving principal.
- Approval decision.
- Timestamp.
- Approved operation scope.
- Relevant plan version.

Approval of one plan version must not automatically authorize a materially changed plan.

## 15. Stage 12 — Transformation Execution

### Objective

Execute approved operations and generate output artifacts.

### Execution Responsibilities

- Validate plan preconditions.
- Resolve adapter capabilities.
- Check authorization.
- Apply resource limits.
- Execute operations.
- Capture execution metadata.
- Store generated outputs.
- Record failures.
- Preserve source files.

### Output Isolation

Generated outputs must be distinguishable from original inputs.

A transformation should not overwrite its source by default.

### Execution Result

The result should identify:

- Operation identifier.
- Input resources.
- Output artifacts.
- Execution status.
- Adapter and version.
- Duration.
- Warnings.
- Errors.

## 16. Stage 13 — Independent Verification

### Objective

Determine whether generated artifacts satisfy their expected requirements.

### Verification Examples

- PDF readability.
- JSON schema validation.
- CSV structural consistency.
- Python syntax validation.
- Spreadsheet integrity.
- File hash checks.
- Output existence and size.
- Transformation-specific invariants.

### Verification Outcomes

| Result | Meaning |
|---|---|
| `passed` | All required checks passed |
| `failed` | One or more required checks failed |
| `partially_passed` | Some checks passed and others failed |
| `inconclusive` | Available evidence is insufficient |
| `skipped` | Verification was not applicable or authorized |

### Critical Rule

Execution success and verification success must be stored independently.

A generated file may exist even when verification fails.

Such output must not be represented as verified.

## 17. Stage 14 — Reporting

### Objective

Present a clear record of the processing operation.

### Report Sections

- Processing summary.
- Input inventory.
- Registration results.
- Classification results.
- Extraction summary.
- Analysis findings.
- Discovered relationships.
- Proposed transformations.
- Approval history.
- Execution results.
- Generated artifacts.
- Verification results.
- Warnings and failures.
- Processing duration.
- Adapter and provider metadata.

Reports should distinguish:

- Deterministic findings.
- Heuristic findings.
- AI-assisted findings.
- User-approved operations.
- Verified outcomes.
- Registration failures and recovery outcomes.

## 18. Background Job, Queue, and Recovery Flow

Long-running operations should execute outside HTTP request handlers.

Registration recovery and processing-job execution are separate background workflows.

### 18.1 Durable Registration Recovery

The intended registration workflow is:

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB as PostgreSQL
    participant Staging
    participant Worker
    participant Storage

    Client->>API: Submit registration request
    API->>DB: Begin admission and acquire project/staging locks
    API->>Staging: Validate ready staging content
    API->>DB: Create durable operation
    DB-->>API: Commit operation
    API-->>Client: Accepted with operation ID

    Worker->>DB: Discover and claim eligible operation
    DB-->>Worker: Operation and lease generation
    Worker->>Staging: Read durable staged content
    Worker->>Storage: Publish immutable object
    Storage-->>Worker: Publication result
    Worker->>Storage: Verify object content
    Storage-->>Worker: Verified size and digest
    Worker->>DB: Create FileAsset and complete operation
    DB-->>Worker: Commit finalization
```

This sequence describes the designed workflow, not the current operational implementation.

### 18.2 Registration Recovery Rules

PostgreSQL is the source of truth for accepted registration operations.

A recovery worker must be able to discover unfinished operations directly from the database.

Redis and Celery may accelerate execution, but a lost or duplicated queue message must not make accepted operations permanently undiscoverable.

The worker design must account for:

- Process termination.
- Machine restart.
- Duplicate task delivery.
- Lease expiration.
- Stale workers.
- Temporary storage unavailability.
- Temporary database connectivity failures.
- Ambiguous transaction outcomes.
- Missing or inconsistent storage objects.

### 18.3 Processing-Job Queue Flow

The intended processing-job flow is:

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB as PostgreSQL
    participant Queue as Redis
    participant Worker
    participant Engine
    participant Storage

    Client->>API: Submit processing request
    API->>DB: Create job record
    DB-->>API: Job identifier
    API->>Queue: Publish job reference
    API-->>Client: Accepted with job identifier

    Queue->>Worker: Deliver job
    Worker->>DB: Claim and validate job
    Worker->>Engine: Execute processing
    Engine->>Storage: Read original inputs
    Engine->>Storage: Write output artifacts
    Engine-->>Worker: Processing result
    Worker->>DB: Persist final job state
```

This is the intended processing architecture. The complete processing-job implementation remains future work.

### 18.4 Queue Reliability

Redis is a transport and coordination component, not the authoritative database for durable application records.

The implementation must consider:

- Duplicate task delivery.
- Worker crashes.
- Retry policies.
- Task timeouts.
- Stale running jobs.
- Job recovery.
- Idempotent execution.
- Result persistence.

Job creation and queue publication must be designed to avoid losing accepted work when one operation succeeds and the other fails.

A transactional outbox or another reliable publication strategy should be evaluated before production use.

## 19. Failure Handling

Failures should be explicit and traceable.

### 19.1 Failure Categories

- Input validation failure.
- Unsupported format.
- Classification failure.
- Extraction failure.
- Analysis failure.
- Adapter failure.
- Storage failure.
- Database failure.
- Queue failure.
- Provider failure.
- Transformation failure.
- Verification failure.
- Resource-limit violation.
- Authorization failure.
- Registration integrity conflict.
- Missing staging content.
- Ambiguous registration outcome.
- Stale worker or expired lease.

### 19.2 Registration Failure Classification

The designed registration workflow distinguishes:

| Category | Example | Intended Handling |
|---|---|---|
| Transient | Temporary storage unavailability | Scheduled retry |
| Ambiguous | Database commit acknowledgement lost | Inspect durable database state |
| Permanent | Definitive validation rejection | Terminal failure if no object remains |
| Integrity | Existing object has unexpected content | `NEEDS_ATTENTION` |
| Operational | Missing staging content or permissions failure | Retry when safe or investigate |

After the configured automatic-attempt limit, an operation should enter `NEEDS_ATTENTION` rather than being silently discarded.

The initial proposed defaults are:

| Setting | Proposed value |
|---|---:|
| Maximum automatic claims | 8 |
| Initial retry delay | 5 seconds |
| Backoff multiplier | 2 |
| Maximum retry delay | 15 minutes |
| Retry jitter | ±20% |
| Lease duration | 2 minutes |
| Lease renewal interval | 30 seconds |

These are design defaults, not operational worker configuration.

### 19.3 General Failure Rules

- Preserve original inputs.
- Record the failing stage.
- Capture safe diagnostic information.
- Avoid exposing secrets.
- Avoid retrying permanent failures indefinitely.
- Retry only operations with defined retry behavior.
- Preserve partial results when safe and meaningful.
- Do not blindly delete permanent objects after ambiguous database commits.
- Do not let stale workers finalize operations.
- Do not remove staging content referenced by unfinished operations.
- Do not reverse completed registration because staging cleanup failed.

## 20. Resource Management

File processing can consume substantial memory, CPU, disk, and execution time.

Every processing stage should operate within configurable limits.

Potential controls include:

- Maximum file size.
- Maximum archive expansion size.
- Maximum archive nesting depth.
- Maximum number of archive entries.
- Maximum extraction time.
- Maximum worker memory.
- Maximum concurrent processing jobs.
- Maximum generated output size.
- Maximum AI request size.
- Maximum staging retention period.
- Maximum registration retry count.
- Maximum worker lease duration and renewal policy.

Limits should be enforced before resource exhaustion occurs.

## 21. Data Lifecycle and Retention

Data retention must be explicit.

The platform should distinguish:

- Original files.
- Ephemeral staging files.
- Durable staging files.
- Permanent storage objects.
- Extracted content.
- Analysis results.
- Generated artifacts.
- Processing reports.
- Registration-operation records.
- Audit records.

Retention and deletion policies must consider:

- User authorization.
- Project ownership.
- Legal requirements.
- Storage constraints.
- Dependency relationships.
- Recovery requirements.
- Active registration operations.
- Outstanding processing jobs.

Deleting a project must not accidentally remove resources still referenced by another authorized project.

Registration-operation records may be required for auditability and recovery analysis. Their retention policy must be defined separately from temporary staging cleanup.

A staging cleanup failure must not reverse a completed registration.

## 22. Local and Cloud Data Flow

### Local Processing

1. Desktop application obtains authorized filesystem access.
2. Local runtime validates inputs.
3. Processing components access local storage.
4. The engine executes supported deterministic operations.
5. Generated artifacts are stored locally.
6. Results are presented to the user.
7. Cloud services are used only when explicitly required and authorized.

### Cloud Processing

1. Web client submits a request.
2. Backend validates authentication, authorization, and input.
3. Original files enter controlled staging.
4. Accepted registration intent is persisted in PostgreSQL.
5. Registration workers publish and verify permanent objects.
6. File assets become available after successful database finalization.
7. Processing jobs are created for registered inputs.
8. Workers execute the engine.
9. Outputs and results are persisted.
10. Client retrieves job status and results.

The two environments must share compatible processing semantics without requiring identical deployment models.

## 23. Data Provenance

Every meaningful output should be traceable.

Provenance may include:

- Original file identifier.
- Original file hash.
- Registration operation identifier.
- Processing job identifier.
- Processing stage.
- Adapter identifier and version.
- AI provider and model when applicable.
- Transformation plan identifier.
- Approval record.
- Generated artifact identifier.
- Verification result.

Provenance should be sufficient to explain how an output was produced without unnecessarily retaining sensitive content.

## 24. Data Flow Security Boundaries

The following boundaries require explicit controls:

1. Client to backend.
2. Backend to temporary staging.
3. Backend to PostgreSQL.
4. Backend to permanent storage.
5. Backend to job queue.
6. Worker to PostgreSQL.
7. Worker to durable staging.
8. Worker to permanent storage.
9. Worker to format adapters.
10. Engine to AI providers.
11. Desktop runtime to local filesystem.
12. Generated artifacts to client downloads.

Each boundary must enforce relevant authentication, authorization, validation, and resource policies.

Additional registration controls include:

- Project ownership and authorization at the API boundary.
- Active-project validation during admission.
- Project-scoped idempotency.
- Immutable storage-key assignment.
- Lease-generation fencing.
- No-overwrite storage behavior.
- Explicit handling of integrity conflicts.
- Safe staging cleanup coordination.

Service-layer project validation is not a substitute for authentication or API-level resource authorization.

## 25. Data Flow Acceptance Criteria

The data flow design is considered ready for implementation when:

- Acquisition and validation responsibilities are defined.
- File identity and storage identity are separated.
- Registration operations and processing jobs have distinct responsibilities.
- Registration lifecycle states and transitions are explicit.
- Project-scoped idempotency is defined.
- Worker leases and fencing are defined.
- Cross-system consistency limitations are documented.
- Durable staging and cleanup responsibilities are defined.
- Recovery from ambiguous database outcomes is defined.
- Classification and extraction outputs are structured.
- Analysis findings retain provenance.
- Transformation plans are separate from execution.
- Approval is explicit where required.
- Generated artifacts are isolated from original inputs.
- Verification is independent of execution.
- Failures are traceable.
- Resource limits are considered.
- Local and cloud execution boundaries are defined.

Implementation acceptance additionally requires tests for:

- Concurrent idempotent admission.
- Duplicate task delivery.
- Lease expiration and reclaim.
- Stale worker fencing.
- Matching and mismatching existing storage objects.
- Worker interruption during publication and finalization.
- Ambiguous database commit acknowledgement.
- Missing durable staging content.
- Cleanup failure after successful registration.
- Database and storage reconciliation.

These implementation tests are future requirements, not claims of current coverage.

## 26. Document Status

**Document status:** Active — Evolving.

**Current implementation milestone:** M2 — File Management Foundation.

**Current engineering focus:** Sprint 5A — Durable File Registration Database Foundation.

### Implemented Foundations

- Asynchronous ephemeral file staging.
- Incremental upload-size enforcement.
- SHA-256 calculation.
- Staged-file verification.
- Local storage abstraction and implementation.
- Atomic no-overwrite local storage publication.
- Initial workspace, project, ingestion-batch, and file-asset schema.
- Existing best-effort file registration service.
- Durable `FileRegistrationOperation` database model.
- Six-state registration status model.
- Database constraints for registration invariants.
- Project-scoped idempotency uniqueness.
- FileAsset-to-registration-operation relationship.

### Designed but Not Yet Implemented

- Durable staging subsystem.
- Registration admission service.
- Idempotent request handling.
- Registration worker.
- PostgreSQL-based operation discovery and claiming.
- Lease renewal and fencing enforcement.
- Content-aware idempotent storage publication.
- Atomic database finalization of FileAsset and operation state.
- Automatic retry scheduling.
- Ambiguous-commit recovery.
- Staging janitor and safe cleanup coordination.
- Automated storage/database reconciliation.
- Complete ingestion-batch lifecycle coordination.
- Processing-job execution workflow.

### Current Status

The database foundation for durable registration has been implemented and migrated.

The state model and recovery architecture have been defined, but the complete durable registration workflow is not operational.

The existing `register_staged_file` service retains its best-effort compensation behavior until the durable workflow replaces it.

The data flow document will evolve as implementation establishes and verifies the corresponding application contracts, services, workers, and recovery behavior.
