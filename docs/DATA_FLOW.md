# ForgeStruct — Data Flow and Processing Lifecycle

**Document:** Data Flow and Processing Lifecycle
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document describes how information moves through ForgeStruct, from initial file acquisition to verified output and reporting.

It defines:

- File acquisition.
- Input validation.
- Storage.
- Registration.
- Classification.
- Extraction.
- Analysis.
- Relationship discovery.
- Transformation planning.
- Approval.
- Transformation execution.
- Verification.
- Reporting.
- Failure handling.

The purpose is to establish a predictable, traceable, and secure processing lifecycle.

## 2. Fundamental Data Flow Principles

### 2.1 Preserve Original Inputs

Original files are immutable processing inputs by default.

Transformations produce new artifacts rather than silently modifying the source.

### 2.2 Validate Before Processing

Untrusted inputs must pass initial validation before expensive processing begins.

### 2.3 Track Every Processing Stage

Each processing operation must have an identifiable execution context and lifecycle state.

### 2.4 Separate Analysis from Execution

Identifying an issue does not authorize a transformation.

The system must generate an inspectable plan and obtain required approval before executing consequential changes.

### 2.5 Verify Independently

Transformation execution and output verification are separate operations.

### 2.6 Maintain Provenance

Generated findings and artifacts should be traceable to their source files, processing operations, and relevant adapter versions.

## 3. High-Level Processing Lifecycle

```mermaid
flowchart TD
    A["File or Project Acquisition"] --> B["Input Validation"]
    B --> C{"Input Accepted?"}
    C -->|No| X["Reject and Report"]
    C -->|Yes| D["Calculate Cryptographic Hash"]
    D --> E["Register File"]
    E --> F["Store Original"]
    F --> G["Create Processing Job"]
    G --> H["Classify File"]
    H --> I{"Supported Format?"}
    I -->|No| U["Unsupported Format Report"]
    I -->|Yes| J["Extract Content"]
    J --> K["Analyze Structure"]
    K --> L["Discover Relationships"]
    L --> M["Generate Findings"]
    M --> N["Create Transformation Plan"]
    N --> O{"Approval Required?"}
    O -->|Yes| P["Await User Approval"]
    O -->|No| Q["Execute Authorized Operation"]
    P -->|Rejected| R["Record Rejection"]
    P -->|Approved| Q
    Q --> S["Generate Output Artifact"]
    S --> T["Verify Output"]
    T --> V["Generate Processing Report"]
    U --> V
    R --> V
    X --> V
```

The actual workflow may skip stages when they are not applicable.

For example, a read-only analysis request does not need to execute a transformation.

## 4. Stage 1 — Acquisition

### Objective

Accept file content from an authorized client and place it in a controlled
temporary staging area before persistent storage and registration.

### Possible Sources

- Browser file upload.
- Desktop file selection.
- Directory acquisition.
- Existing managed workspace.
- Future supported external storage integrations.

These are planned acquisition sources. An HTTP upload endpoint and client-facing
acquisition APIs are not implemented yet.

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

### Current Staging Implementation

The file staging service:

1. Creates a temporary staging file.
2. Consumes asynchronous byte chunks incrementally.
3. Enforces `MAX_UPLOAD_SIZE_BYTES` while streaming.
4. Calculates SHA-256 incrementally.
5. Records the final size and digest.
6. Flushes and synchronizes the staged file.
7. Removes the temporary file when its staging context exits.

The staging service does not load the entire upload into memory. It rejects
invalid chunk types and oversized uploads.

### Rules

- Enforce configured upload limits while streaming.
- Do not rely on `Content-Length` as the sole size check.
- Reject invalid input references.
- Avoid trusting filenames as identifiers.
- Prevent path traversal.
- Do not automatically execute uploaded content.
- Preserve directory structure only through controlled logical paths.

## 5. Stage 2 — Input Validation

### Objective

Determine whether staged input is eligible for persistent registration.

### Current Registration Validation

- Validates staged-file size and SHA-256 metadata.
- Independently reads the staged file to verify its actual size and digest.
- Rejects staged paths that are symbolic links or non-regular files.
- Sanitizes the original filename to a basename.
- Validates filename, extension, media-type, and storage-backend metadata.
- Validates that the target project exists and is active.
- Validates that an optional ingestion batch belongs to the target project
  and is in a writable state.

Project and ingestion-batch rows are locked during the relevant state checks.

### Remaining Validation Work

The current service-layer checks do not implement the complete future
validation pipeline.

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

## 6. Stage 3 — Integrity and Registration

### Objective

Create a stable logical identity for each accepted file and associate it
with its project and persistent storage object.

### Current Processing

1. Validate the staged-file metadata.
2. Independently verify the staged file's actual size and SHA-256 digest.
3. Generate a platform-controlled file identifier and storage key.
4. Validate and lock the target project.
5. Validate and, when supplied, lock the associated ingestion batch.
6. Persist the file through the configured storage backend.
7. Create the `FileAsset` database record.
8. Flush the database changes and commit the registration transaction.

The registration service owns its database transaction and expects a session
without an already active transaction.

### Initial Integrity Strategy

SHA-256 is used for content integrity verification.

The hash identifies file content, not user ownership or authorization.

### Important Distinctions

- File identity is separate from filename.
- Storage location is separate from logical identity.
- Identical content may exist in multiple projects.
- Deduplication must respect authorization and isolation boundaries.
- A storage key is not an authorization credential.

### Transaction Consistency

PostgreSQL transactions and persistent storage operations cannot participate
in one atomic transaction.

The current registration workflow uses best-effort compensation. If
registration fails after an object is stored, the service attempts to delete
that object.

This does not guarantee atomic consistency. An ambiguous database commit
outcome can leave a database record referencing a deleted object, while
failed compensation can leave an orphaned object.

Durable reconciliation for missing objects and orphaned storage objects
remains future work.

### Expected Result

A registered file with:

- Stable identifier.
- Project association.
- Content hash.
- File metadata.
- Storage reference.
- Registration timestamp.
- Lifecycle state.

## 7. Stage 4 — Original File Storage

### Objective

Store accepted source files safely under application-controlled storage keys.

### Initial Implementation

Local filesystem storage through the `StorageBackend` abstraction.

### Current Storage Rules

- Generate canonical UUID storage keys.
- Do not use raw user filenames as storage paths.
- Reject symbolic links and non-regular source files.
- Write objects to temporary files inside the storage root.
- Flush and synchronize completed temporary file contents.
- Publish completed objects atomically without overwriting existing objects.
- Inspect existing objects using `lstat`.
- Attempt temporary-file cleanup after storage operations.
- Log persistent temporary-file cleanup failures.
- Fail explicitly when an unsupported storage provider is selected.

The storage root must remain application-controlled. The implementation does
not guarantee protection against hostile local processes racing filesystem
operations.

### Storage Categories

- Original inputs.
- Temporary processing files.
- Generated artifacts.
- Quarantined files.

Temporary files must have explicit cleanup policies. Durable reconciliation
of abandoned storage artifacts is not yet implemented.

## 8. Stage 5 — Processing Job Creation

### Objective

Create a durable record representing the requested processing operation.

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
| pending | Created and awaiting execution |
| queued | Accepted by the processing queue |
| running | Worker is executing the job |
| awaiting_approval | Waiting for required authorization |
| completed | Processing completed successfully |
| partially_completed | Some operations succeeded |
| failed | Processing failed |
| cancelled | Processing was cancelled |
| rejected | Request or operation was rejected |

Job state transitions must be validated.

A terminal state must not silently transition back to an active state.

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
| passed | All required checks passed |
| failed | One or more required checks failed |
| partially_passed | Some checks passed and others failed |
| inconclusive | Available evidence is insufficient |
| skipped | Verification was not applicable or authorized |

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

## 18. Background Job and Queue Flow

Long-running operations should execute outside HTTP request handlers.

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
    Worker->>DB: Mark job running
    Worker->>Engine: Execute processing
    Engine->>Storage: Read original inputs
    Engine->>Storage: Write outputs
    Engine-->>Worker: Processing result
    Worker->>DB: Persist final job state
```

### Queue Reliability

Redis is a transport and coordination component, not the authoritative job database.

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

### Failure Categories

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

### Failure Rules

- Preserve original inputs.
- Record the failing stage.
- Capture safe diagnostic information.
- Avoid exposing secrets.
- Avoid retrying permanent failures indefinitely.
- Retry only operations with defined retry behavior.
- Preserve partial results when safe and meaningful.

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

Limits should be enforced before resource exhaustion occurs.

## 21. Data Lifecycle and Retention

Data retention must be explicit.

The platform should distinguish:

- Original files.
- Temporary files.
- Extracted content.
- Analysis results.
- Generated artifacts.
- Processing reports.
- Audit records.

Retention and deletion policies must consider:

- User authorization.
- Project ownership.
- Legal requirements.
- Storage constraints.
- Dependency relationships.
- Recovery requirements.

Deleting a project must not accidentally remove resources still referenced by another authorized project.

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
2. Backend validates authorization and input.
3. Original files enter managed storage.
4. Processing jobs are queued.
5. Workers execute the engine.
6. Outputs and results are persisted.
7. Client retrieves job status and results.

The two environments must share compatible processing semantics without requiring identical deployment models.

## 23. Data Provenance

Every meaningful output should be traceable.

Provenance may include:

- Original file identifier.
- Original file hash.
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
2. Backend to storage.
3. Backend to job queue.
4. Worker to storage.
5. Worker to format adapters.
6. Engine to AI providers.
7. Desktop runtime to local filesystem.
8. Generated artifacts to client downloads.

Each boundary must enforce relevant authentication, authorization, validation, and resource policies.

## 25. Data Flow Acceptance Criteria

The data flow design is considered ready for implementation when:

- Acquisition and validation responsibilities are defined.
- File identity and storage identity are separated.
- Processing lifecycle states are explicit.
- Classification and extraction outputs are structured.
- Analysis findings retain provenance.
- Transformation plans are separate from execution.
- Approval is explicit where required.
- Generated artifacts are isolated from original inputs.
- Verification is independent of execution.
- Failures are traceable.
- Resource limits are considered.
- Local and cloud execution boundaries are defined.

---

## 26. Document Status

**Status:** Proposed.

**Implementation status:** Not yet implemented.

This document defines the intended processing lifecycle. Implementation details may evolve as contracts, database models, and worker behavior are developed.
