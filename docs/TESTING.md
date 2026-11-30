# ForgeStruct — Testing Strategy

**Document:** Testing Strategy and Quality Engineering
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document defines the testing strategy for ForgeStruct.

The objective is to establish measurable confidence in application correctness, security, reliability, maintainability, and performance.

A feature is not considered complete merely because it executes without raising an exception.

Testing must establish that the feature produces the expected result, handles invalid input safely, and preserves existing system guarantees.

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

## 3. Testing Technology

Initial testing stack:

| Area | Technology |
|---|---|
| Python tests | Pytest |
| Coverage | pytest-cov |
| Python linting | Ruff |
| Static typing | Mypy |
| API testing | HTTPX |
| Database integration | PostgreSQL |
| Frontend tests | Vitest |
| Browser automation | Playwright |
| Container validation | Docker Compose |
| Security checks | Dedicated security and dependency scanners |

Tool versions must be pinned or constrained through project dependency management.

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

## 5. Unit Testing

Unit tests validate isolated application behavior.

Primary targets:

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
- Domain models.

### Requirements

- Tests should avoid unnecessary external services.
- Dependencies should be injected or replaced with controlled test doubles.
- Each test should verify a meaningful behavior.
- Edge cases and invalid inputs must be included.
- Tests must not depend on execution order.
- Test names should describe the expected behavior.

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

### Requirements

- Use isolated test databases.
- Never run integration tests against production data.
- Create and clean up test resources safely.
- Verify database constraints.
- Verify transaction behavior.
- Test rollback and failure handling.
- Avoid relying on implementation-specific database state.

PostgreSQL integration tests must use PostgreSQL rather than assuming SQLite behaves identically.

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
9. Container build validation.
10. Secret scanning.
11. Dependency vulnerability scanning.

Frontend linting, type checking, unit tests, and production builds will be added when frontend applications are introduced.

Security scans should initially distinguish report-only checks from blocking checks according to the project roadmap.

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

## 22. Document Status

**Status:** Proposed testing strategy.

**Implementation status:** Testing infrastructure and application test suites will be introduced incrementally during the engineering milestones.

## Current Verified Baseline

The file staging and registration sprint has passed the following verification
checks.

### Automated Tests

- 97 tests passed.
- 2 tests skipped.
- 99 tests collected.
- Warnings treated as errors.

Coverage includes:

- Local storage behavior and storage-key validation.
- Storage collision handling and temporary-file cleanup.
- Storage factory and configuration behavior.
- Streaming file staging and incremental size enforcement.
- SHA-256 calculation during staging.
- Staged-file metadata and content verification.
- File registration metadata validation.
- Project and ingestion-batch validation.
- Database persistence and storage integration.
- Compensation after database flush failure.
- Cancellation behavior during storage and registration.
- Cancellation during staging writes and temporary-file cleanup.
- Waiting for in-flight filesystem worker operations before cleanup.

Two symbolic-link tests are skipped on Windows because the environment
does not permit their creation without additional permissions.

### Static Analysis

The following checks passed:

- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run mypy --explicit-package-bases backend`

Mypy reported no issues across 32 source files.

### Implemented File Management Foundation

The following service-layer capabilities are implemented:

- Asynchronous chunk-based file staging.
- Incremental upload-size enforcement.
- Incremental SHA-256 calculation.
- Temporary staging-file cleanup.
- Staged-file metadata and content verification.
- File registration service.
- Project-state validation.
- Optional ingestion-batch ownership and state validation.
- Local persistent storage integration.
- Database registration and best-effort storage compensation.
- Unit and integration tests for the implemented workflows.

### Remaining Work

The following capabilities still require implementation and verification:

- File registration and upload API endpoints.
- Authentication and resource-level authorization.
- File inventory and retrieval endpoints.
- Durable reconciliation of orphaned storage objects and database records
  referencing missing objects.
- Recovery handling for ambiguous database commit outcomes.
- Actual file-format identification and classification.
- Malware scanning and quarantine workflows.
- Complete client-facing upload workflow.
- Multi-file and directory acquisition.
- Production-grade cross-system consistency guarantees.

The file management milestone remains in progress until its remaining
acceptance criteria are satisfied.
