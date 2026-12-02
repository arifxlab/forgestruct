# ForgeStruct — Data Flow

**Document Version:** 0.3
**Last Updated:** 2026-12-02
**Status:** Sprint 5D implementation complete; sprint closure pending final verification and commit.

---

## 1. Purpose

This document describes how data moves through ForgeStruct's file acquisition, staging, registration, storage, and processing boundaries.

It distinguishes implemented behavior from planned capabilities. A described future flow is not evidence that its API, worker, scheduler, or processing implementation already exists.

## 2. Core Data Flow Principles

ForgeStruct follows these principles:

1. PostgreSQL is the source of truth for durable registration state.
2. Staged files are not permanent file assets.
3. Registration operations are persisted independently from file assets.
4. Storage publication must be verified using the actual stored object.
5. File registration completion and FileAsset creation occur atomically in PostgreSQL.
6. Worker claims must be protected against stale workers through lease fencing.
7. Retries must be bounded and scheduled durably.
8. Redis is not a correctness dependency for registration recovery.
9. File content is untrusted input.
10. Future extraction and transformation stages must not be confused with registration.

## 3. High-Level Registration Flow

The implemented durable registration flow is:

```mermaid
flowchart TD
    A[File acquisition] --> B[Durable staging]
    B --> C[Registration admission]
    C --> D[Validate project and request]
    D --> E[Verify staged content]
    E --> F[Persist PENDING operation]
    F --> G[Worker claims operation]
    G --> H[PROCESSING with lease]
    H --> I[Publish or reuse storage object]
    I --> J[Inspect actual stored object]
    J --> K{Content matches?}
    K -->|Yes| L[Atomic database completion]
    K -->|No| M[Failure or NEEDS_ATTENTION]
    L --> N[FileAsset AVAILABLE]
```

The diagram represents the durable registration service and worker flow. It does not imply that an HTTP upload API, continuous worker daemon, scheduler, or complete reconciliation service is already implemented.

## 4. File Acquisition and Staging

Acquisition receives file content from an upstream caller. Staging temporarily holds that content before durable registration.

ForgeStruct has two distinct staging concepts:

### 4.1 Ephemeral staging

Ephemeral staging is intended for short-lived workflows. It does not provide the durable ownership and recovery guarantees of the durable staging subsystem.

### 4.2 Durable staging

The durable local staging implementation separates incoming uploads from ready-to-register objects.

The conceptual lifecycle is:

```text
Incoming upload
    |
    v
Temporary .part object
    |
    v
Write and validate content
    |
    v
Flush file contents
    |
    v
Publish ready staging object
    |
    v
Registration admission
```

The ready staging object is addressed by its staging key. Its immutability is a contractual requirement of the staging workflow, not an operating-system guarantee against every other local process.

The durable staging subsystem supports the registration workflow, but it does not yet include a scheduled janitor or complete cleanup lifecycle.

### 4.3 Staging limitations

The current local filesystem implementation has known limitations:

- File contents are flushed, but directory-entry changes are not guaranteed to survive every power-loss scenario.
- Filesystem operations can have time-of-check/time-of-use races.
- A hostile local process with sufficient filesystem permissions may modify a ready object.
- Symlink protections reduce risk but cannot eliminate every race involving local filesystem changes.
- Lifecycle coordination for cleanup is not yet implemented as a janitor service.
- Abandoned partial uploads and residual ready objects require future cleanup handling.

These limitations must be considered when deploying the local staging backend in environments with untrusted local processes or strict power-loss durability requirements.

## 5. Registration Admission

Admission converts a staged file into a durable registration operation.

The admission service performs the following responsibilities:

1. Validate the target project.
2. Require the project to be ACTIVE for new registration admission.
3. Validate an optional ingestion batch association.
4. Validate registration metadata.
5. Verify the actual staged object and its content metadata.
6. Coordinate staging ownership using PostgreSQL advisory locking.
7. Apply project-scoped idempotency rules.
8. Persist a PENDING `FileRegistrationOperation`.

The admission service owns its database transaction. It expects no pre-existing active transaction on the supplied session.

### 5.1 Content verification

Admission does not blindly trust the caller's declared metadata.

It verifies the staged content and uses the actual content characteristics when constructing the registration fingerprint and operation record.

The fingerprint includes canonicalized registration identity data, including:

- Project identifier.
- Optional batch identifier.
- Normalized filename and extension.
- Normalized media type.
- Actual content size.
- Lowercase SHA-256 digest.
- Storage backend identity.

The staging key and idempotency key are not part of the content fingerprint.

### 5.2 Idempotency

Idempotency keys are scoped by project.

| Request condition | Behavior |
|---|---|
| Same project, same key, same fingerprint | Return the existing operation |
| Same project, same key, different fingerprint | Reject as an idempotency conflict |
| New key | Admit a new registration operation |

A matching existing operation can be returned even if its project has subsequently been archived or its original staging object has been cleaned up. This avoids turning a legitimate retry into a new registration.

A new registration still requires an ACTIVE project.

Once an operation has been accepted, later project archival does not automatically invalidate that accepted work.

## 6. Durable Registration State

Registration state is persisted in `FileRegistrationOperation`.

The operation is separate from `FileAsset` and `IngestionBatch` because registration can be pending, retried, or require attention before a usable file asset exists.

### 6.1 Operation states

| State | Meaning |
|---|---|
| PENDING | Accepted and waiting for a worker claim |
| PROCESSING | Claimed by a worker with an active lease |
| RETRY_WAIT | Waiting until its next retry time |
| COMPLETED | Registration completed successfully |
| FAILED | Registration reached a permanent failure |
| NEEDS_ATTENTION | Automated processing stopped because intervention or a recovery decision is required |

### 6.2 State transitions

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PROCESSING
    RETRY_WAIT --> PROCESSING
    PROCESSING --> COMPLETED
    PROCESSING --> RETRY_WAIT
    PROCESSING --> FAILED
    PROCESSING --> NEEDS_ATTENTION
    PROCESSING --> PROCESSING: Expired lease reclaimed
```

An expired PROCESSING lease can be reclaimed. Reclaiming increments the lease generation so that an earlier worker cannot continue making valid state changes.

COMPLETED and FAILED are terminal states in the current workflow. NEEDS_ATTENTION requires an authorized recovery decision before any future requeue behavior.

## 7. Worker Claim and Lease Lifecycle

The registration worker claims operations from PostgreSQL.

### 7.1 Claim eligibility

The claim operation considers:

- PENDING operations.
- RETRY_WAIT operations whose retry time is due.
- PROCESSING operations whose lease has expired.

PostgreSQL row locking with `FOR UPDATE SKIP LOCKED` allows concurrent workers to claim different eligible operations without relying on Redis for correctness.

### 7.2 Lease ownership

A claim records lease information, including:

- Lease owner.
- Lease expiry.
- Lease generation.
- Attempt count.

The database clock is authoritative for lease validity.

### 7.3 Fencing

Worker mutations are fenced using the operation identity, PROCESSING state, lease generation, and lease ownership/validity conditions.

A stale worker whose lease has expired or whose generation has been superseded must not be able to complete or otherwise mutate the operation as the current owner.

### 7.4 Lease renewal

The worker renews its lease through a separate database session.

If renewal fails, the worker treats the lease as lost. It must not assume that it still owns the operation.

## 8. Permanent Storage Publication

After a successful claim, the worker processes the staged object and publishes or reuses the corresponding permanent storage object.

The storage key is deterministic for the registration operation.

The publication workflow is designed to avoid overwriting an existing permanent object.

### 8.1 Existing object handling

If an object already exists at the deterministic storage key, the worker inspects it rather than assuming that its existence proves correctness.

A matching object can be reused. A mismatched object is treated as an integrity problem.

This supports safe retries when a previous attempt may have published an object before failing to complete its database transaction.

### 8.2 Storage inspection

The storage backend inspection operation retrieves actual object metadata, including:

- Object existence.
- Actual size.
- SHA-256 digest.

The worker compares the inspected object with the expected registration metadata before allowing database completion.

Storage metadata supplied by a caller is not a substitute for inspecting the actual stored object.

## 9. Atomic Registration Completion

Successful completion creates the `FileAsset` and marks the associated registration operation COMPLETED in the same PostgreSQL transaction.

The completion workflow verifies:

1. The operation is still eligible for completion.
2. The worker still owns the valid lease generation.
3. The actual permanent object matches the expected size.
4. The actual permanent object matches the expected SHA-256 digest.
5. The resulting asset references the correct registration operation.

The transaction prevents a successfully completed operation from being committed independently of its corresponding FileAsset creation.

The resulting FileAsset becomes AVAILABLE.

The completion service also supports matching idempotent replay behavior rather than blindly creating another asset.

## 10. Failure and Retry Flow

Worker failures are classified according to their nature.

| Failure category | Expected behavior |
|---|---|
| Transient processing/storage failure | Schedule RETRY_WAIT when attempts remain |
| Permanent failure | Transition to FAILED |
| Integrity or recovery problem | Transition to NEEDS_ATTENTION |
| Lease lost | Stop treating the current claim as owned |
| Retry limit exhausted | Transition to NEEDS_ATTENTION |

Retry scheduling uses bounded exponential backoff with jitter.

Failure diagnostics are bounded and sanitized. Raw file content and unrestricted traceback data are not stored as operation diagnostics.

### 10.1 Recovery boundaries

The current implementation supports durable claims, retries, lease fencing, object verification, and safe reuse of matching existing objects.

It does not yet provide a complete reconciliation system.

In particular, the current implementation does not include:

- A continuously running reconciliation loop.
- Automated detection and repair of every orphaned storage object.
- Automated restoration of missing permanent objects.
- A complete ambiguous-commit reconciliation workflow.
- An operator-facing recovery and repair interface.

These are future capabilities, not current guarantees.

## 11. Worker Execution Model

The implemented worker exposes `run_once()`.

A single invocation attempts to claim and process one eligible registration operation.

It reports an outcome such as:

- NO_WORK
- COMPLETED
- RETRY_WAIT
- FAILED
- NEEDS_ATTENTION
- LEASE_LOST

The current implementation does not provide a continuously running daemon, scheduling service, deployment supervisor, or Celery integration.

A future execution environment can invoke the worker repeatedly or integrate it with a scheduler. PostgreSQL remains the correctness authority regardless of the eventual scheduling mechanism.

## 12. Staging Cleanup Lifecycle

Staging cleanup is not yet a complete automated subsystem.

Future cleanup responsibilities include:

- Removing abandoned partial uploads.
- Removing ready staging objects after successful registration.
- Removing residual staging objects after terminal failures where safe.
- Avoiding deletion while an admission request owns a staging object.
- Coordinating cleanup with PostgreSQL lifecycle state.
- Retaining sufficient information for safe recovery.

The admission workflow already uses PostgreSQL advisory-lock coordination for ready staging ownership. A future janitor must use compatible coordination to avoid racing active admission.

No automated janitor or scheduled cleanup worker is currently provided.

## 13. Legacy Registration Path

The existing legacy `register_staged_file` service remains in the codebase.

It is a transitional, best-effort registration path with compensation behavior. It must not be described as equivalent to the newer durable operation and worker lifecycle.

The durable registration flow is built around `FileRegistrationOperation`, explicit worker claims, leases, fencing, and atomic completion.

The legacy service has not been globally removed or replaced.

## 14. Ingestion Batch Relationship

An optional ingestion batch can be associated with a registration operation.

The operation and its FileAsset maintain their own registration lifecycle.

The current worker does not implement complete batch status aggregation. In particular, it does not automatically derive and persist a final batch status from all associated registration operations.

Batch lifecycle coordination and aggregation remain future work.

## 15. Database and Storage Boundaries

PostgreSQL stores durable application state:

- Projects.
- Ingestion batches.
- Registration operations.
- File assets.
- Relationships and lifecycle metadata.

The storage backend stores permanent file objects.

The staging backend stores temporary acquisition objects.

These boundaries are intentional:

- A staged object is not automatically a FileAsset.
- A permanent object is not automatically a completed registration.
- A database operation is not completed merely because storage publication succeeded.
- A FileAsset is made available through the atomic completion transaction.

Redis may support future scheduling, caching, or coordination needs, but it is not the source of truth for durable registration state.

## 16. Observability and Diagnostics

Registration processing should be traceable through structured application logs and request/operation context.

Diagnostics must remain bounded and must not expose file contents, credentials, or other sensitive data.

Useful operational identifiers include:

- Registration operation ID.
- Project ID.
- Ingestion batch ID, when present.
- Lease generation.
- Worker identity.
- Attempt count.
- Resulting FileAsset ID, when completed.

The current worker provides processing outcomes, but a full operational dashboard and recovery interface are not yet implemented.

## 17. Security and Trust Boundaries

All uploaded file content and caller-provided metadata are untrusted.

The registration pipeline must:

- Validate project ownership and lifecycle eligibility.
- Verify staged content instead of trusting declared metadata.
- Use deterministic storage keys and prevent unintended overwrites.
- Verify actual permanent object size and digest.
- Fence stale workers.
- Avoid exposing raw file contents in diagnostics.
- Keep temporary staging separate from permanent storage.
- Treat local filesystem permissions and symlink behavior as deployment security concerns.

Registration does not imply that a file is safe to parse, render, or execute.

Future PDF and other format adapters must operate under explicit content-validation and resource-limit policies.

## 18. Future File Intelligence Flow

The following is a planned processing flow, not a claim that the corresponding extraction pipeline is already implemented:

```mermaid
flowchart TD
    A[Available FileAsset] --> B[Content-based format detection]
    B --> C{Supported format?}
    C -->|Yes| D[Select format adapter]
    C -->|No| E[Unsupported format result]
    D --> F[Extract metadata and content]
    F --> G[Validate and normalize output]
    G --> H[Persist extraction results]
    H --> I[Expose processing result]
```

The first product vertical slice is PDF intelligence.

It will focus on real PDF content detection, metadata and page information extraction, normalized output, persistence, and testable end-to-end behavior.

## 19. Current Worker Configuration

The current registration worker defaults are:

| Setting | Default |
|---|---:|
| Lease duration | 120 seconds |
| Lease renewal interval | 30 seconds |
| Maximum attempts | 8 |
| Initial retry delay | 5 seconds |
| Backoff multiplier | 2 |
| Maximum retry delay | 900 seconds |
| Retry jitter ratio | 0.2 (±20%) |

These values are configurable. The worker uses bounded retry scheduling rather than unbounded immediate retries.

## 20. Test Coverage

The current test suite covers the implemented staging, admission, durable operation, worker, lease, storage verification, and completion behavior.

Worker integration coverage includes:

- `test_worker_registers_staged_file_and_completes_operation`
- `test_worker_reuses_existing_matching_permanent_object`
- `test_worker_marks_missing_staging_object_as_needs_attention`

The suite also covers relevant failure paths, concurrency behavior, idempotency, state transitions, and storage integrity.

The current suite does not establish complete production recovery coverage. Automated reconciliation, janitor scheduling, API-level authorization, full end-to-end upload-to-extraction processing, and deployment-level worker scheduling remain outstanding.

## 21. Outstanding Work

The following work remains outside the completed Sprint 5D registration implementation:

1. Automated staging cleanup and abandoned partial upload cleanup.
2. Safe cleanup of residual ready staging objects.
3. Storage orphan and missing-object reconciliation.
4. Long-running worker execution and scheduling integration.
5. Complete ingestion batch lifecycle aggregation.
6. Upload and registration API authorization and ownership enforcement.
7. File inventory and registration lifecycle endpoints.
8. Content-based format detection.
9. PDF metadata and page-text extraction.
10. Persisted normalized extraction results.
11. Resource limits and format-specific security controls.
12. Malware scanning integration and multi-file acquisition workflows.

## 22. Current Implementation Status

**Sprint 5D — Durable Registration Worker: Implementation Complete**

Implemented capabilities:

- Durable registration operation state.
- Durable local staging foundation.
- Registration admission and project-scoped idempotency.
- PostgreSQL-backed worker claims.
- Lease ownership and renewal.
- Generation-based fencing.
- Bounded retry scheduling.
- Permanent storage publication and inspection.
- Matching existing-object reuse.
- Atomic FileAsset creation and registration completion.
- Worker `run_once()` processing.

Not yet implemented:

- Continuous worker daemon and scheduler.
- Staging janitor and cleanup scheduling.
- Automated storage reconciliation.
- Complete ambiguous-commit recovery workflow.
- Batch lifecycle aggregation.
- Full upload API and authorization workflow.
- PDF intelligence and extraction pipeline.

**Verification baseline:** 314 passed, 15 skipped, 0 failed; 329 tests collected. All 15 skips are related to Windows symbolic-link creation limitations in the current environment.

Sprint closure remains pending consolidated documentation verification, final repository checks, and commit/push.

---

**End of Document**
