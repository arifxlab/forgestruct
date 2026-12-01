# ForgeStruct — Testing Strategy

**Document:** Testing Strategy and Quality Engineering
**Version:** 0.2
**Status:** Active — Evolving
**Last Updated:** 2026-12-01

---

## 1. Purpose

This document defines the testing strategy for ForgeStruct.

The objective is to establish measurable confidence in application correctness, security, reliability, maintainability, and performance.

A feature is not considered complete merely because it executes without raising an exception.

Testing must establish that the feature produces the expected result, handles invalid input safely, and preserves existing system guarantees.

This document distinguishes between:

- Implemented and verified testing capabilities.
- Designed testing requirements for planned components.
- Future testing infrastructure and quality gates.

A planned test scenario must never be presented as an already verified guarantee.

## 2. Testing Principles

### 2.1 Test Observable Behavior

Tests should validate externally observable behavior rather than depend unnecessarily on internal implementation details.

### 2.2 Test at Multiple Levels

No single testing layer is sufficient.

Unit, integration, contract, security, performance, and end-to-end tests serve different purposes.

### 2.3 Deterministic by Default

The mandatory test suite must produce predictable results.

External APIs, AI providers, network services, and time-dependent behavior should be controlled or mocked where appropriate.

### 2.4 Isolated Test Environments

Tests must not depend on personal files, production services, or uncontrolled developer-machine state.

### 2.5 Test Failure Paths

Invalid inputs, missing permissions, unavailable providers, resource exhaustion, and interrupted jobs must be tested.

### 2.6 Verification Is Independent

Successful execution does not automatically prove a correct transformation.

Output verification must be performed independently against the operation's expected postconditions.

### 2.7 Database Constraints Are Part of the Contract

Application-level validation is not a substitute for database-enforced integrity.

Integration tests must verify important constraints against the production database engine.

### 2.8 Recovery Must Be Tested as a Distributed Workflow

Operations involving PostgreSQL, permanent storage, staging, and background workers must account for interruption and ambiguous outcomes.

A successful storage operation does not prove that its database transaction committed, and a failed acknowledgement does not prove that the transaction rolled back.

Recovery tests must validate durable state and observable outcomes rather than assume that an exception means an operation failed.

## 3. Testing Technology

Initial testing stack:

| Area | Technology |
|---|---|
| Python tests | Pytest |
| Async tests | pytest-asyncio |
| Coverage | pytest-cov |
| Python linting | Ruff |
| Static typing | Mypy |
| API testing | HTTPX |
| Database integration | PostgreSQL |
| Database migrations | Alembic |
| Frontend tests | Vitest |
| Browser automation | Playwright |
| Container validation | Docker Compose |
| Security checks | Dedicated security and dependency scanners |

Tool versions must be pinned or constrained through project dependency management.

The current backend test environment uses PostgreSQL integration tests and local storage tests.

Redis, Celery, frontend testing, and browser automation are planned for milestones that introduce those components.

## 4. Test Classification

ForgeStruct uses the following test categories:

| Category | Purpose |
|---|---|
| Unit | Validate isolated logic |
| Integration | Validate interactions between components |
| Contract | Validate interface compatibility |
| End-to-end | Validate complete workflows |
| Security | Validate security guarantees |
| Performance | Measure resource use and responsiveness |
| Regression | Prevent previously fixed defects from returning |
| Acceptance | Validate user-facing requirements |

The required test categories depend on the feature's risk, complexity, and external dependencies.

## 5. Unit Testing

Unit tests validate isolated application behavior.

Primary targets include:

- Classification rules.
- File metadata processing.
- Hash generation.
- Validation logic.
- Adapter selection.
- Transformation planning.
- Permission checks.
- Result normalization.
- Error mapping.
- Resource policy enforcement.
- Cancellation behavior.
- Retry and backoff calculations.
- Deterministic storage-key generation.

### Requirements

- Tests should avoid unnecessary external services.
- Dependencies should be injected or replaced with controlled test doubles.
- Each test should verify a meaningful behavior.
- Edge cases and invalid inputs must be included.
- Tests must not depend on execution order.
- Test names should describe the expected behavior.
- Time-dependent behavior should use controllable clocks where practical.
- Cancellation tests should verify cleanup and completion of in-flight operations.

## 6. Integration Testing

Integration tests validate interactions between real application components.

Initial targets:

- FastAPI and application services.
- SQLAlchemy and PostgreSQL.
- Alembic migrations.
- Storage abstraction.
- Adapter registry and adapters.
- Redis and job submission.
- Celery workers.
- Job state transitions.
- Artifact persistence.
- API authentication and authorization.
- Durable file registration operations.
- Database-enforced idempotency and ownership constraints.

### Requirements

- Use isolated test databases.
- Never run integration tests against production data.
- Create and clean up test resources safely.
- Verify database constraints.
- Verify transaction behavior.
- Test rollback and failure handling.
- Avoid relying on implementation-specific database state.
- Verify migrations against the intended database engine.

PostgreSQL integration tests must use PostgreSQL rather than assuming SQLite behaves identically.

### 6.1 Database Integrity Testing

Database tests must verify important invariants independently of application-level validation.

For durable registration, the database must enforce:

- Valid registration operation states.
- Lease fields only when an operation is PROCESSING.
- Retry scheduling fields only when an operation is RETRY_WAIT.
- Nonnegative attempt counts, lease generations, and file sizes.
- Project-scoped idempotency-key uniqueness.
- Staging-key uniqueness.
- Permanent storage-location uniqueness within registration operations.
- Project and ingestion-batch ownership consistency.
- Valid FileAsset-to-registration-operation references.
- At most one managed FileAsset per registration operation.

Tests should use direct SQL where necessary to prove that database constraints cannot be bypassed through ORM behavior.

### 6.2 Durable Registration Recovery Testing

The following scenarios are required when the registration worker and recovery subsystem are implemented:

- Claiming eligible PENDING operations.
- Claiming due RETRY_WAIT operations.
- Reclaiming expired PROCESSING leases.
- Incrementing lease generations.
- Rejecting stale worker finalization.
- Preventing concurrent workers from successfully finalizing the same operation.
- Handling duplicate delivery.
- Verifying existing storage objects before publication.
- Detecting conflicting content at deterministic storage keys.
- Recovering after worker interruption.
- Recovering after ambiguous database commit outcomes.
- Preserving completed operations when cleanup fails.
- Detecting missing staging content.
- Preventing cleanup of staging content referenced by unfinished operations.
- Moving exhausted operations to NEEDS_ATTENTION.

These are future acceptance requirements, not currently implemented test coverage.

## 7. Contract Testing

Contract tests ensure that implementations honor their declared interfaces.

### Adapter Contracts

Every adapter must be tested for:

- Identity and metadata validity.
- Declared capabilities.
- Supported format identification.
- Input validation.
- Standardized result structure.
- Error normalization.
- Resource policy compliance.
- Unsupported operation handling.

An adapter must not advertise capabilities it cannot actually perform.

### Storage Contracts

Every storage backend must be tested for:

- Successful object publication.
- Canonical storage-key handling.
- Collision behavior.
- No-overwrite guarantees.
- Deletion behavior.
- Existence checks.
- Failure behavior.
- Temporary artifact handling.

The storage contract must establish that a failed publication does not expose a partially written canonical object.

The durable registration workflow will additionally require a reliable way to inspect or verify an existing object's size and SHA-256 digest.

### Provider Contracts

AI provider implementations must be tested for:

- Provider identity.
- Request normalization.
- Response normalization.
- Error handling.
- Timeout behavior.
- Usage metadata.
- Structured output validation.

Contract tests should be reusable across implementations.

## 8. End-to-End Testing

End-to-end tests validate complete workflows through application interfaces.

Initial workflows:

1. Register a file.
2. Identify its actual format.
3. Extract its content.
4. Analyze its structure.
5. Generate a transformation plan.
6. Request user approval.
7. Execute an approved transformation.
8. Verify the resulting artifact.
9. Generate a processing report.

Additional workflows:

- Register multiple files.
- Process a directory.
- Process an archive.
- Handle unsupported formats.
- Cancel an operation.
- Recover from a worker failure.
- Retrieve previous job results.

E2E tests should validate actual user-visible outcomes rather than merely HTTP status codes.

These workflows are planned; the complete user-facing API and processing pipeline are not yet implemented.

## 9. API Testing

API tests must validate:

- Request validation.
- Response schemas.
- Authentication.
- Authorization.
- Resource ownership.
- Pagination.
- Filtering.
- Error responses.
- Rate limiting.
- Invalid identifiers.
- Missing resources.
- Duplicate requests where idempotency is required.

Tests should verify that unauthorized users cannot access resources belonging to other users or tenants.

For registration admission, future API tests must verify:

- A project must be ACTIVE when a registration intent is accepted.
- A repeated idempotency key with the same request fingerprint returns the existing operation.
- Reusing an idempotency key with different content produces a conflict.
- Idempotency keys are scoped to their project.
- An accepted operation can finish after its project is archived.

These API behaviors are requirements for the future registration endpoints, not currently verified API capabilities.

## 10. Security Testing

Security testing is mandatory for file-processing functionality.

### 10.1 Malicious Files

Test:

- Incorrect file extensions.
- MIME type mismatches.
- Malformed documents.
- Corrupted archives.
- Unexpected binary content.
- Extremely large inputs.
- Parser failure behavior.

### 10.2 Path Traversal

Test attempts to access paths outside authorized storage locations.

Examples include:

- Relative traversal sequences.
- Absolute paths.
- Windows-specific path traversal.
- Encoded traversal sequences.
- Symbolic link abuse where applicable.

### 10.3 Archive Bombs

Test:

- Excessive decompression ratios.
- Excessive archive entry counts.
- Excessive nesting.
- Oversized extracted content.
- Invalid archive metadata.

### 10.4 Authorization

Test:

- Unauthorized file access.
- Cross-tenant access.
- Unauthorized transformation execution.
- Approval bypass attempts.
- Invalid ownership references.

### 10.5 AI Security

Test:

- Prompt injection in extracted content.
- Attempts to disclose secrets.
- Unauthorized tool invocation.
- Malicious structured output.
- External transmission without authorization.

Security tests must use safe fixtures and controlled environments.

## 11. Performance Testing

Performance tests measure system behavior under realistic workloads.

Initial scenarios:

- Small and large file registration.
- Multiple simultaneous uploads.
- Large document extraction.
- Archive processing.
- Database query performance.
- Background job throughput.
- Concurrent transformations.
- Memory consumption.
- Cancellation behavior.
- Concurrent registration claims.
- Storage publication and verification.

### Metrics

Track where relevant:

- Processing duration.
- CPU utilization.
- Memory consumption.
- Storage consumption.
- Database query duration.
- Queue latency.
- Worker throughput.
- Error rate.
- Registration recovery duration.
- Retry frequency.
- Lease expiration and reclamation frequency.

Performance expectations must be defined alongside actual workload characteristics.

No universal processing-time guarantee should be claimed for arbitrary file formats.

## 12. AI Testing

AI functionality requires specialized testing because model responses may be variable.

### Mandatory Offline Tests

- Mock provider responses.
- Invalid JSON responses.
- Schema violations.
- Missing required fields.
- Unexpected fields.
- Empty responses.
- Timeout behavior.
- Rate limit handling.
- Provider unavailability.
- Prompt injection fixtures.
- Sensitive-data handling.

### Evaluation Tests

Where useful, maintain curated evaluation datasets for:

- Classification quality.
- Summary quality.
- Extraction quality.
- Relationship suggestions.
- Transformation recommendations.

Evaluation results must distinguish model-generated judgments from deterministic correctness checks.

External provider tests must not be required for ordinary offline development.

## 13. Regression Testing

Every fixed defect should receive a regression test where practical.

Regression tests should cover:

- Previously incorrect behavior.
- Boundary conditions.
- Data integrity.
- Security failures.
- API compatibility.
- Adapter compatibility.
- Migration behavior.
- Cancellation and cleanup.
- Idempotency.
- Transaction and recovery behavior.

A defect should not be considered permanently resolved solely because the original manual reproduction no longer fails.

## 14. Test Fixtures and Sample Data

Fixtures must be maintained under:

`tests/fixtures/`

Organize fixtures by category:

- Code.
- Documents.
- Structured data.
- Media.
- Archives.
- Malformed inputs.
- Security test cases.

Fixture requirements:

- Use synthetic or appropriately licensed sample content.
- Avoid personal or confidential information.
- Keep fixtures reasonably small.
- Document unusual or intentionally malformed samples.
- Include expected results where appropriate.
- Preserve reproducibility.

Large performance fixtures should be generated during tests rather than unnecessarily committed to Git.

## 15. Test Environment Management

Testing environments must be separate from development and production environments.

Requirements:

- Dedicated test configuration.
- Isolated database.
- Isolated Redis namespace or instance.
- Temporary storage.
- Controlled environment variables.
- Cleanup after test execution.
- No production credentials.
- No uncontrolled external API dependencies.

Integration and E2E tests may require Docker services.

Unit tests must remain runnable without Docker whenever possible.

PostgreSQL integration tests must use a dedicated test database and must never target production.

## 16. Coverage Strategy

Coverage is a diagnostic metric, not proof of correctness.

The project should progressively establish coverage expectations.

Initial policy:

- Measure statement coverage.
- Enable branch coverage.
- Identify untested critical paths.
- Prioritize security and data-integrity logic.
- Avoid writing meaningless tests solely to increase percentages.

Coverage thresholds should become stricter as stable application modules are implemented.

Coverage reporting is planned; no project-wide coverage percentage is currently claimed.

## 17. CI Testing Pipeline

The GitHub Actions pipeline should execute the following stages:

1. Environment setup.
2. Dependency installation from the lockfile.
3. Ruff lint checks.
4. Ruff formatting checks.
5. Mypy static analysis.
6. Unit tests.
7. Coverage reporting.
8. Integration tests with required services.
9. Alembic migration validation.
10. Container build validation.
11. Secret scanning.
12. Dependency vulnerability scanning.

Frontend linting, type checking, unit tests, and production builds will be added when frontend applications are introduced.

Security scans should initially distinguish report-only checks from blocking checks according to the project roadmap.

The CI pipeline is not yet considered implemented until the workflow exists and passes on a clean GitHub Actions run.

## 18. Failure Handling

Testing infrastructure must make failures visible.

Requirements:

- Preserve useful failure output.
- Identify failing test cases.
- Avoid swallowing exceptions.
- Capture relevant logs without exposing secrets.
- Clean up temporary resources.
- Prevent flaky tests from being treated as reliable evidence.

Retries must not conceal deterministic application defects.

For distributed registration workflows, tests must distinguish:

- Transient failures that can be retried.
- Ambiguous outcomes that require state reconciliation.
- Permanent failures that should not be retried.
- Integrity failures that require investigation.

A worker exception alone must never be treated as proof that a database transaction or storage publication did not succeed.

## 19. Test Naming and Organization

Recommended structure:

```text
tests/
├── unit/
│   ├── classification/
│   ├── extraction/
│   ├── analysis/
│   ├── planning/
│   └── verification/
├── integration/
│   ├── api/
│   ├── database/
│   ├── storage/
│   ├── adapters/
│   └── worker/
├── contract/
│   ├── adapters/
│   └── providers/
├── e2e/
├── security/
├── performance/
└── fixtures/
```

Tests should use descriptive names such as:

`test_rejects_archive_when_extracted_size_exceeds_limit`

The repository may evolve this structure as modules are implemented.

## 20. Definition of Done

A feature is ready for completion when:

- Its acceptance criteria are satisfied.
- Relevant unit tests pass.
- Required integration tests pass.
- Contract tests pass where applicable.
- Security implications are evaluated.
- Error paths are tested.
- Static analysis passes.
- Documentation is updated.
- No known critical regression remains.
- Verification evidence is available.

Not every feature requires every test category. The required test depth must reflect its risk and complexity.

For database changes, the definition of done also includes:

- Migration upgrade verification.
- Migration downgrade review.
- Database constraint verification.
- ORM metadata and migration consistency.
- A clean Alembic autogenerate check.

For durable registration, completion additionally requires recovery and reconciliation tests that prove the documented invariants under interruption and concurrent execution.

## 21. Testing Acceptance Criteria

The testing strategy is considered implemented when:

- Test environments are reproducible.
- Unit tests run offline.
- Integration tests use isolated services.
- Adapter contracts are reusable.
- Provider contracts are reusable.
- Critical security cases have fixtures.
- CI executes mandatory checks.
- Coverage is measured.
- Test failures are visible.
- Feature completion requires evidence.

These criteria will be satisfied incrementally as the project roadmap progresses.

## 22. Document Status

**Status:** Active — Evolving.

**Implementation status:** The backend has an established unit and PostgreSQL integration testing foundation. Database constraints, migrations, storage behavior, and file-registration foundations have automated verification.

The broader testing strategy remains under implementation. CI automation, coverage enforcement, API security testing, worker recovery testing, and end-to-end workflows are not yet considered complete.

---

## 23. Current Verified Baseline

The following results represent the latest verified Sprint 5A development baseline as of 2026-12-01.

### 23.1 Automated Tests

- 118 tests passed.
- 2 tests skipped.
- 120 tests collected.
- No test failures.

The two skipped tests concern symbolic-link behavior on Windows, where symbolic-link creation is unavailable under the current test environment's permissions.

### 23.2 Test Coverage

Verified test coverage includes:

**Storage and staging**

- Local storage behavior and storage-key validation.
- Storage collision handling.
- Atomic no-overwrite publication.
- Temporary-file cleanup.
- Streaming file staging.
- Incremental size enforcement.
- SHA-256 calculation during staging.
- Staged-file metadata and content verification.
- Cancellation during staging writes.
- Waiting for in-flight filesystem worker operations before cleanup.

**File registration**

- Registration metadata validation.
- Project-state validation.
- Optional ingestion-batch ownership and state validation.
- Database persistence and storage integration.
- Compensation after database flush failure.
- Cancellation behavior during storage and registration.

**Database domain integrity**

- Valid registration operation states.
- Rejection of invalid registration states.
- Lease-field consistency.
- Retry-schedule consistency.
- Nonnegative attempt counts, lease generations, and file sizes.
- Project-scoped idempotency-key uniqueness.
- Allowing the same idempotency key in different projects.
- Staging-key uniqueness.
- Registration-operation storage-location uniqueness.
- Ingestion-batch and project ownership integrity.
- FileAsset-to-registration-operation relationship.
- Unique FileAsset registration-operation references.

These tests verify the implemented database schema and constraints. They do not establish that a background recovery worker or durable registration lifecycle is operational.

### 23.3 Static Analysis

The following checks passed:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy --explicit-package-bases backend
```

Verified results:

- Ruff linting: all checks passed.
- Ruff formatting: 60 files already formatted.
- Mypy: no issues found in 33 source files.

### 23.4 Database Migration Verification

The following checks passed:

```powershell
uv run alembic check
uv run alembic current
uv run alembic heads
```

Verified results:

- Alembic reported no new upgrade operations.
- Current database revision: `b8128cf55e81`.
- Migration head: `b8128cf55e81`.
- The durable file-registration operations migration is applied to the development PostgreSQL database.
- The migration contains the registration operation table, its constraints and indexes, and the nullable unique FileAsset operation reference.

The development database schema was inspected after migration. The expected tables, columns, constraints, and indexes were present.

### 23.5 Implemented Testing Foundation

The following capabilities are implemented and verified:

- Pytest-based unit and integration test suites.
- PostgreSQL-backed integration fixtures.
- SQLAlchemy database constraint tests.
- Local storage integration tests.
- File staging and registration tests.
- Registration operation schema and integrity tests.
- Alembic migration consistency checks.
- Ruff linting and formatting.
- Mypy static analysis.

### 23.6 Designed but Not Yet Verified

The following capabilities have architectural designs or database foundations but still require implementation and dedicated tests:

- Durable staging admission and lifecycle.
- Background registration worker.
- PostgreSQL-backed worker claiming.
- Lease renewal and expiration recovery.
- Lease-generation fencing.
- Duplicate delivery handling.
- Deterministic storage publication and content verification.
- Atomic database finalization of FileAsset and registration operation.
- Recovery from ambiguous commit outcomes.
- Staging cleanup coordination.
- Automatic retry and backoff.
- NEEDS_ATTENTION investigation workflows.
- Batch completion based on registration outcomes.

Database models and constraints alone do not prove these workflows work correctly.

### 23.7 Remaining Testing Work

The following capabilities still require implementation and verification:

- File registration and upload API endpoints.
- Authentication and resource-level authorization.
- File inventory and retrieval endpoints.
- Durable reconciliation of orphaned storage objects and missing database references.
- Recovery handling for ambiguous database commit outcomes.
- Actual file-format identification and classification.
- Malware scanning and quarantine workflows.
- Complete client-facing upload workflow.
- Multi-file and directory acquisition.
- Production-grade cross-system consistency guarantees.
- Worker concurrency and stale-lease tests.
- GitHub Actions CI pipeline.
- Coverage reporting and thresholds.
- Security and dependency scanning.
- End-to-end processing tests.

The file management milestone remains in progress until its remaining acceptance criteria are satisfied.
