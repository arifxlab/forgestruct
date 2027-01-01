
# ForgeStruct Testing Strategy

**Version:** 0.6
**Last Updated:** 2026-12-17
**Status:** Active Development

## 1. Purpose

This document defines how ForgeStruct is tested and verified.

The testing strategy prioritizes:

- Correct business behavior.
- Database integrity.
- File lifecycle correctness.
- Storage safety.
- Registration reliability.
- Worker coordination and recovery.
- Extraction reliability.
- API contract correctness.
- Regression prevention.

Tests should verify observable behavior rather than implementation details wherever practical.

## 2. Testing Stack

| Tool | Responsibility |
|---|---|
| pytest | Test execution and assertions |
| pytest-asyncio | Asynchronous test support |
| FastAPI TestClient | HTTP endpoint testing |
| SQLAlchemy | Database interaction testing |
| Ruff | Linting and formatting checks |
| mypy | Static type checking |
| Alembic | Database migration verification |
| pypdf | PDF fixture creation and extraction |
| openpyxl | XLSX workbook fixture generation and read-only parsing |
| PostgreSQL | Relational persistence testing |
| Redis | Coordination infrastructure |

## 3. Test Organization

Tests are organized by testing scope and application responsibility.

```text
tests/
├── unit/
│   ├── api/
│   ├── services/
│   ├── storage/
│   ├── test_file_asset_api.py
│   ├── test_file_registration.py
│   ├── test_file_registration_api.py
│   ├── test_file_registration_claim.py
│   ├── test_file_registration_completion.py
│   ├── test_file_registration_failure.py
│   ├── test_file_registration_lease.py
│   ├── test_file_registration_status_api.py
│   └── test_pdf_extraction_api.py
├── integration/
│   ├── test_file_registration_admission_integration.py
│   ├── test_file_registration_claim_integration.py
│   ├── test_file_registration_completion_integration.py
│   ├── test_file_registration_failure_integration.py
│   ├── test_ingestion_batches_integration.py
│   ├── test_file_registration_lease_integration.py
│   ├── test_file_registration_worker_integration.py
│   ├── test_registration_quarantine_integration.py
│   ├── test_registration_quota_lifecycle_integration.py
│   ├── test_registration_recovery_integration.py
│   ├── test_storage_consistency_integration.py
│   ├── test_pdf_lifecycle_api_integration.py
│   └── test_pdf_processing_integration.py
└── ...
```

The tree is representative. The actual repository may contain additional test modules and fixtures.

### Unit Tests

Unit tests verify individual components in isolation.

Examples:

- File format detection.
- Upload validation and API response mapping.
- Registration admission behavior.
- Idempotency handling.
- Registration status and asset retrieval.
- PDF extraction validation.
- XLSX content detection, OOXML validation, shared strings, typed values, formulas, dates, and resource limits.
- Storage operations.
- Asset availability checks.
- Persistence error handling.
- API exception mapping.
- Password hashing and token validation.
- Request-ID/log-context propagation and sensitive-field exclusion.
- Liveness/readiness dependency checks and PDF resource-limit behavior.

External dependencies should be replaced with controlled fixtures or mocks when isolation is appropriate.

### Integration Tests

Integration tests verify interactions between multiple real application components.

Examples:

- File registration with staging and permanent storage.
- Registration worker operation claiming and completion.
- Storage verification and registration state transitions.
- Registration failure and retry behavior.
- Storage retrieval and PDF extraction.
- PDF extraction and database persistence.
- Upload-to-registration-to-extraction lifecycle.
- Database relationship behavior.
- Cross-tenant authorization for project, file, registration, operation, and extraction routes.
- XLSX durable admission, lease renewal, atomic normalized persistence, result pagination, original-byte preservation, and stale-generation rejection.
- Workspace membership role administration.
- Aggregate operation metrics and migration consistency.

Integration tests should exercise meaningful workflows rather than merely repeat unit-test assertions.

## 4. Test Environment

ForgeStruct uses:

- Python 3.12.
- uv for environment and dependency management.
- PostgreSQL for relational persistence.
- Redis for coordination and worker infrastructure.
- Docker Compose for local infrastructure.

Install the dependencies as described in the [README](../README.md#configure-and-install), then run the backend suite:

```powershell
uv run python -m scripts.run_backend_tests
```

Arguments go to pytest, for example `uv run python -m scripts.run_backend_tests tests/integration/test_health.py`. `--unit-only` as the first argument runs `tests/unit` without Docker, with service addresses that nothing listens on.

### Isolation

- **Settings:** the command replaces every application and test setting that it inherits, so an exported `DATABASE_URL` or one in `.env` cannot redirect a migration or test.
- **Proof before migration:** it reads the PostgreSQL system identifier inside its own container and again through the application settings. If they differ, it stops and migrates nothing.
- **Services:** each run has a unique Compose project from `infrastructure/docker/docker-compose.test.yml`. Docker picks free loopback ports, and the data lives in `tmpfs`. The Compose file refuses to start without a project name from the command.
- **Cleanup:** the run removes only its own project, also after a failure or `Ctrl+C`. If the process is killed, its containers stay. List them with `docker ps --all --filter name=forgestruct-test-` and remove a project with `docker rm --force` after checking that no run uses it.
- **Ownership:** the command writes a random token into PostgreSQL and Redis from inside its own containers, and passes the same token to pytest in `FORGESTRUCT_TEST_RUN_TOKEN`. Before any test runs, `tests/integration/conftest.py` reads the token from every configured database and Redis server. If one is missing, unreachable, or different, pytest exits with code 3 and runs nothing. Matching names, ports, and credentials are not enough.
- **Direct pytest:** `uv run pytest` on the integration tests is therefore refused, because no token is set. Never write a token into a server that you did not start for one test run.

`forgestruct_test` serves the integration tests. `forgestruct_lifecycle` is a copy of its migrated schema for the storage-cleanup tests, which need a database without other tests' records. The migration regression test creates and drops its own database on the same server.

`tests/integration/test_backend_test_isolation_integration.py` checks these rules against real services, including an inherited `DATABASE_URL`, direct pytest runs on a matching database, and three runs of which the first stops.

### Expected skips

| Tests | Skipped when | Run in CI by |
|---|---|---|
| Validation runtime (5) and Compose broker (1) integration tests | Docker or the validation executor image is missing, or no broker container is configured | `Dedicated Docker/broker acceptance`, which fails on any skip |
| Database and file-volume restore drill (1) | `FORGESTRUCT_BACKUP_SET_RESTORE_TEST` is not `1` | `Coordinated database and file-storage restore drill` |
| Parser sandbox and CPU-limit unit tests (10) | The host is not Linux | `backend` |
| Full-volume unit tests (2) | `FORGESTRUCT_TEST_SMALL_VOLUME` does not name a small, empty, disposable file system | `backend` and `Clean checkout setup (Linux)`, which mount a 16 MiB tmpfs |
| Symbolic-link storage and staging unit tests | Windows does not allow the user to create symbolic links; enable Developer Mode to run them | `backend` |

`scripts/check_backend_junit_skips.py` fails the `backend` and `Clean checkout setup (Linux)` jobs for any skip outside the first two rows.

## 5. Code Quality Checks

### Ruff

Run:

```powershell
uv run ruff check .
uv run ruff format --check backend tests scripts
```

Expected result:

```text
All checks passed!
```

### mypy

Run:

```powershell
uv run mypy backend scripts --explicit-package-bases
```

It should report `Success: no issues found`.

### Git Diff Validation

Before committing:

```powershell
git diff --check
```

This checks for whitespace errors in the current diff.

A Git message about LF being replaced by CRLF in `uv.lock` is a line-ending warning, not necessarily a whitespace failure.

## 6. Database Migration Verification

`uv run python -m scripts.run_backend_tests` applies every migration to an empty database and runs `alembic check` before the tests. To run only the migration regression tests:

```powershell
uv run python -m scripts.run_backend_tests tests/integration/test_m11_m12_migration_regression.py
```

Expected drift result:

```text
No new upgrade operations detected.
```

`uv run alembic upgrade head`, `current`, and `check` use the development database from the configured `DATABASE_URL`. Do not use them to prepare a test run. `uv run alembic current` and `uv run alembic heads` should show the same single revision.

Migration verification should be performed whenever persistent models or database constraints change.

## 7. Storage Testing

Storage tests verify the behavior of the storage abstraction and its local implementation.

Important cases include:

- Successful object storage.
- Successful object copying.
- Missing source objects.
- Invalid storage keys.
- Destination collisions.
- No-overwrite behavior.
- Temporary file cleanup.
- Destination validation.
- Symlink handling where supported.
- Staged content publication.
- Permanent object verification.
- Content size verification.
- SHA-256 verification.

Storage operations should preserve the integrity of existing stored objects.

Windows-specific test limitations should be distinguished from application failures. For example, symbolic-link tests may be skipped when the operating system or test environment cannot create symbolic links.

## 8. File Registration API Testing

The registration API accepts multipart uploads and admits durable registration operations.

Current endpoint:

```http
POST /projects/{project_id}/files
```

Tests cover:

- Successful multipart upload.
- Streaming upload behavior.
- Upload size limits.
- Declared request-body limits rejected before multipart parsing.
- Streamed request-body limits enforced when Content-Length is absent.
- Distinct ordinary-request and upload-request allowances with request-correlated error responses.
- Missing projects.
- Missing ingestion batches.
- Non-writable or archived project states.
- Invalid metadata.
- Invalid idempotency keys.
- Idempotency replay.
- Idempotency conflicts.
- Staging failures.
- Cleanup of unused staged objects.
- Durable registration admission.
- Correct HTTP status and response serialization.

The successful admission response is:

```http
HTTP/1.1 202 Accepted
```

This response confirms that the registration operation was accepted. It does not mean permanent storage publication or file availability has already completed.

`API_MAX_REQUEST_BODY_BYTES` defaults to 1 MiB and is capped at 16 MiB. The upload route receives an ASGI body allowance equal to `MAX_UPLOAD_SIZE_BYTES` plus that bounded overhead; existing staging validation remains responsible for enforcing the actual file-size limit. The middleware rejects oversized declared bodies before FastAPI parses multipart content and counts streamed bytes when no Content-Length is present. The upload allowance also applies behind the `/api` root path. The upload route checks authentication, project write access, and `API_MAX_CONCURRENT_UPLOADS` before it reads the body.

Focused regression command:

```powershell
uv run python -m scripts.run_backend_tests -q tests/unit/test_request_body_limit.py tests/unit/test_config.py
```

## 9. Registration Status and Asset API Testing

The registration status endpoint is:

```http
GET /projects/{project_id}/file-registrations/{operation_id}
```

The file asset retrieval endpoint is:

```http
GET /files/{file_asset_id}
```

Tests verify:

- Existing registration operation retrieval.
- Missing operation handling.
- Project and operation association.
- Existing file asset retrieval.
- Missing asset handling.
- Response serialization.
- Public asset metadata.
- Appropriate handling of internal storage details.

The asset API must not expose internal storage keys.

## 10. Registration Worker Testing

The registration worker performs durable registration independently of the HTTP upload request.

The worker integration tests verify important parts of the registration lifecycle.

### 10.1 Operation Claiming

Verify:

- Eligible registration operation claiming.
- Worker ownership.
- Lease assignment.
- Prevention of conflicting active ownership.

### 10.2 Lease Management

Verify:

- Lease renewal.
- Lease expiration handling.
- Lost lease behavior.
- Fencing against stale worker completion.

### 10.3 Staging Verification

Verify:

- Existing staged object handling.
- Missing staged object handling.
- Staged metadata verification.
- Size and checksum consistency.

### 10.4 Permanent Storage Publication

Verify:

- Successful publication.
- Existing matching permanent object recovery.
- Storage destination conflicts.
- Permanent object verification.
- Storage key consistency.
- Size verification.
- SHA-256 verification.

### 10.5 Completion and Failure Handling

Verify:

- Successful registration completion.
- File asset availability transition.
- Classified registration failures.
- Retryable failure handling.
- Integrity-related failure handling.
- Retry scheduling and backoff.
- Lost lease and fencing behavior.

### 10.6 Worker Runtime

The worker runner is a separate process.

Its runtime behavior includes:

- Unique worker identity.
- Configured polling interval.
- Shutdown signal handling.
- Iteration-level exception logging.
- Continued polling after iteration-level failures.
- Database engine disposal during shutdown.

Deployment-level process supervision and automatic restart policies are not currently provided by the application itself.

## 11. PDF Extraction Testing

PDF extraction tests cover both valid documents and failure conditions.

### Successful Extraction

Verify:

- PDF metadata extraction.
- Page count.
- Page numbering.
- Page text extraction.
- Empty page text handling.
- Multi-page document handling.

### Invalid Input

Verify appropriate errors for:

- Non-PDF input.
- Malformed PDF files.
- Missing source files.
- Encrypted documents.
- Unsupported input formats.
- Non-regular source files.

### Asynchronous Execution

Verify that the asynchronous extraction interface returns the same normalized result as the underlying extraction engine.

## 12. PDF Asset Extraction Testing

Asset extraction tests verify the integration between database assets, storage, and PDF parsing.

Important scenarios:

- Existing available asset.
- Missing asset.
- Asset with an unavailable status.
- Storage backend resolution.
- Successful temporary copy.
- Extraction from the temporary copy.
- Temporary resource cleanup.
- Original stored file remains unchanged.
- Storage and extraction failures propagate correctly.

The service should not persist extraction records. Persistence belongs to the dedicated persistence service.

## 13. PDF Persistence Testing

Persistence tests verify database behavior and transactional integrity.

Important scenarios:

- Successful extraction record creation.
- Successful page record creation.
- Missing asset.
- Unavailable asset.
- Duplicate extraction prevention.
- Correct metadata persistence.
- Correct page numbering.
- Empty page text persistence.
- Foreign key integrity.
- Unique constraint enforcement.
- Transaction rollback on failure.

The asset row lock and unique extraction constraint should protect against competing attempts to persist extraction results for the same asset.

## 14. PDF API Testing

The PDF API endpoint is:

```http
POST /files/{file_asset_id}/pdf-extraction
```

Tests verify:

| Scenario | Expected status |
|---|---:|
| Successful extraction | 201 |
| Missing asset | 404 |
| Asset unavailable | 409 |
| Duplicate extraction | 409 |
| Unsupported format | 415 |
| Invalid PDF | 422 |
| Encrypted PDF | 422 |
| Invalid UUID | 422 |

Tests also verify response serialization, including extraction metadata and page records.

Service behavior should be tested independently from HTTP response mapping.

## 15. PDF Integration Workflow

The PDF integration test exercises the actual processing workflow.

It verifies the following sequence:

```text
Create PDF Fixture
       |
       v
Register File
       |
       v
Create FileAsset
       |
       v
Run PDF Processing
       |
       v
Copy from Storage
       |
       v
Extract PDF Content
       |
       v
Persist Extraction
       |
       v
Query Database
       |
       v
Verify Persisted Result
```

The test uses a generated PDF fixture and a local storage directory.

It verifies that:

- The file is registered through the actual registration service.
- The stored object is used by the extraction workflow.
- PDF extraction runs through the actual processing services.
- Extraction metadata is persisted.
- Page records are persisted.
- The original stored PDF remains available.

## 16. Full File Lifecycle Integration Testing

The lifecycle integration test covers the relationship between upload, registration, and PDF extraction.

The expected workflow is:

```text
HTTP Multipart Upload
         |
         v
Durable Staging
         |
         v
Registration Admission
         |
         v
HTTP 202 Accepted
         |
         v
Registration Worker
         |
         v
Permanent Storage Publication
         |
         v
Registration Completion
         |
         v
AVAILABLE FileAsset
         |
         v
PDF Extraction Request
         |
         v
Extraction Persistence
         |
         v
Verify Final Result
```

This workflow verifies that the file-registration lifecycle and PDF extraction lifecycle work together without treating them as a single operation.

The integration coverage uses generated test data and local infrastructure rather than requiring an external document or AI provider.

### XLSX Processing and Security Coverage

The XLSX parser tests generate real workbooks and modify package XML where the fixture must represent shared strings, cached formula values, adversarial dimensions, or malformed relationships. Coverage includes arbitrary ZIP and DOCX classification regressions; XLSM/XLTX/XLSB rejection; duplicate entries, unsafe paths, external relationships, forbidden XML declarations; entry, compressed/expanded byte, XML depth, shared-string, cell-content, worksheet, physical-cell, coordinate, output, and timeout limits; ordered sheet visibility and empty worksheets; typed strings, precision-preserving numeric text, booleans, errors, dates and both date systems; formula text with cached and absent cached values; and no formula execution.

Lifecycle/API integration coverage verifies authorized admission, shared operation polling and lease renewal, durable worker execution, batched cell persistence in the fenced transaction, stale-claim rollback, result retrieval, keyset page boundaries/order, generic 404 behavior for cross-asset worksheet IDs, reader/writer roles, authentication, and unchanged original bytes/SHA-256. Cancellation tests prove storage-copy cleanup waits for copy completion and parser temporary-directory/admission ownership remains until the underlying thread exits after cancellation or timeout. Existing PDF/DOCX lifecycle suites remain required regression checks.

## 17. Running Focused Tests

Run file registration API tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/unit/test_file_registration_api.py
```

Run registration status API tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/unit/test_file_registration_status_api.py
```

Run file asset API tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/unit/test_file_asset_api.py
```

Run registration worker integration tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/integration/test_file_registration_worker_integration.py
```

Run PDF extraction API tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/unit/test_pdf_extraction_api.py
```

Run PDF integration tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/integration/test_pdf_processing_integration.py
```

Run XLSX parser and ownership tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/unit/test_xlsx_extraction.py tests/unit/services/test_xlsx_asset_extraction.py
```

Run XLSX worker/API integration tests:

```powershell
uv run python -m scripts.run_backend_tests -v tests/integration/test_xlsx_processing_integration.py
```

Run the complete file lifecycle integration test:

```powershell
uv run python -m scripts.run_backend_tests -v tests/integration/test_pdf_lifecycle_api_integration.py
```

Run the complete suite:

```powershell
uv run python -m scripts.run_backend_tests -v
```

Focused tests are useful during development. The full suite remains the regression gate before a sprint is considered complete.

## 18. Historical Verification Baseline (Sprint 7)

This section preserves the Sprint 7 verification record and is not the current project-wide result. See the README's [Current verification](../README.md#current-verification) table for the latest measured tests, skips, and static/database checks.

**Sprint 7 verification baseline:**

| Check | Result |
|---|---|
| Ruff | Passed |
| mypy | Passed |
| pytest passed | 350 |
| pytest skipped | 16 |
| pytest failed | 0 |
| Focused registration/PDF integration tests | 5 passed |
| Alembic current | `49972ecf9ff8` |
| Alembic migration check | No new upgrade operations detected |

The full regression suite completed with:

```text
350 passed, 16 skipped, 0 failed
```

The focused integration suite completed with:

```text
5 passed
```

The 16 skipped tests are associated with symbolic-link creation limitations in the Windows test environment.

Static checks completed successfully:

```text
Ruff: All checks passed
mypy: Success: no issues found in 60 source files
```

These results record the observed Sprint 7 verification. They do not replace rerunning relevant checks after future code changes.

## 19. Test Quality Guidelines

New tests should:

1. Verify externally observable behavior.
2. Cover meaningful success and failure paths.
3. Avoid dependence on test execution order.
4. Use isolated test data.
5. Clean up temporary resources.
6. Avoid accessing production infrastructure.
7. Test database constraints where relevant.
8. Keep unit and integration responsibilities distinct.
9. Avoid unnecessary mocks in integration tests.
10. Remain deterministic and maintainable.

Tests should not be added merely to increase test count. Each test should protect a real behavior or prevent a meaningful regression.

## 20. Sprint Completion Gate

Before completing a sprint:

- [ ] Relevant focused tests pass.
- [ ] Full regression suite passes when required by the scope.
- [ ] Ruff passes.
- [ ] mypy passes.
- [ ] Database migrations apply successfully when applicable.
- [ ] Alembic reports no unexpected schema differences.
- [ ] `git diff --check` reports no whitespace errors.
- [ ] Documentation reflects the actual implementation.
- [ ] Changes are committed and pushed.

A sprint is complete when its delivered functionality works, is verified, and is documented.

## 21. Future Testing Coverage

Future milestones should add tests for:

- Additional document formats.
- Transformation pipelines.
- More extensive worker crash and recovery scenarios.
- Multi-worker contention and concurrency.
- Retry and lease expiration edge cases.
- Automated staging cleanup.
- Storage/database reconciliation.
- AI provider failures.
- Embedding generation.
- Additional resource limits and security boundaries (hard memory/CPU limits remain open).
- Production storage providers.

New testing requirements should evolve alongside implemented capabilities rather than being treated as proof that planned features already exist.

## 22. M9 Search and Retrieval

PostgreSQL-specific search behavior must run against PostgreSQL, not SQLite. The command below starts and migrates a disposable one; the integration fixtures use transactions and roll back their test data.

Backend search, API authorization/validation, and deletion/purge lifecycle coverage:

```powershell
uv run python -m scripts.run_backend_tests -q tests/unit/test_deleted_asset_visibility.py
uv run python -m scripts.run_backend_tests -q tests/integration/test_project_search_service_integration.py tests/integration/test_project_search_api_integration.py tests/integration/test_file_deletion_integration.py
```

The service integration tests cover all persisted extraction formats, phrase and multi-term queries, filename matching, query bounds, result relevance and metadata, deterministic pagination, content replacement, failed-operation/tombstone exclusion, and representative GIN query plans. API tests cover project-reader authorization, cross-project isolation, response provenance, pagination, and invalid requests; file-deletion integration coverage verifies that TXT extraction rows are purged along with other derived content.

Frontend tests in `apps/web` cover input/form submission, safe snippet rendering, loading/empty/error states, format filtering, pagination, query cancellation, and extraction links. Run `npm test` and `npm run build` there, then verify the generated OpenAPI contract with `npm run check:api`.

## 23. M10 Load and Reliability

```powershell
uv run python -m scripts.load_test --report load-report.json
```

This needs Docker and takes about two minutes. It uses its own PostgreSQL, Redis, API, and worker processes, and exits with an error if a check fails. [`M10_EXIT_CRITERIA.md`](M10_EXIT_CRITERIA.md#load-test) describes the phases and their thresholds. The CI job `Load and reliability` runs the same command and keeps the report. The test calls the API directly.

`scripts/verify_proxy_downloads.py` tests downloads through the real Nginx with clients that read slowly, stop reading, or disconnect. It creates test data, needs `APP_ENV=testing`, and runs inside the API container of a disposable Compose stack. The CI job `Authenticated browser E2E` shows the command and also fails if Nginx stored a response on disk.

To run the full-volume tests on Linux, mount a small tmpfs and set `FORGESTRUCT_TEST_SMALL_VOLUME` to its path. The tests refuse a file system larger than 64 MiB, because they fill it.

## M12 Reconstruction Behavior Benchmark

```powershell
npm ci --prefix apps/web
uv run python -m scripts.reconstruction_behavior_benchmark tests/fixtures/reconstruction/m12.9-v2/corpus.json results.json
```

The command rebuilds each project, builds the result with its own `npm run build`, and compares it with the source in a browser. It fails on any difference, and also if the comparison does not notice a deliberately damaged copy. It needs the Playwright Chromium, or an installed browser named in `RECONSTRUCTION_BENCHMARK_BROWSER_CHANNEL`, such as `msedge`. Never use it on an uploaded project, because the project's code runs on your machine. [`M12.9_RECONSTRUCTION_BENCHMARK.md`](M12.9_RECONSTRUCTION_BENCHMARK.md) explains what the result means. The CI job `Reconstruction behavior benchmark` runs the development projects.

## 24. M11 Deployment and Recovery Verification

Run the following from the repository root after preparing production secrets/hosts in `.env`. Use a distinct Compose project name and non-default loopback ports for disposable verification so named volumes cannot collide with another deployment:

```powershell
$env:COMPOSE_PROJECT_NAME = "forgestruct-m11-verify"
$env:FORGESTRUCT_ENV_FILE = "../../.env"
$env:POSTGRES_PORT = "25432"
$env:REDIS_PORT = "26379"
$env:FORGESTRUCT_HTTP_BIND_ADDRESS = "127.0.0.1"
$env:FORGESTRUCT_HTTP_PORT = "28080"
docker compose --env-file .env -f infrastructure/docker/docker-compose.yml config --quiet
docker compose --env-file .env -f infrastructure/docker/docker-compose.yml build
docker compose --env-file .env -f infrastructure/docker/docker-compose.yml run --rm migrate
docker compose --env-file .env -f infrastructure/docker/docker-compose.yml up -d --wait
```

Check `http://127.0.0.1:28080/`, an SPA route, `/api/health/live`, `/api/health/ready`, and `/api/health/workers`; verify `/api/not-a-route` returns the API's JSON 404 rather than the SPA shell. Inspect only `web`'s published ports; PostgreSQL and Redis mappings are loopback-only. For a live TLS deployment, use the HTTPS Compose override with a real certificate directory and domain; a local HTTP test is not evidence of public HTTPS.

Create an operator-selected backup outside the application container, verify it, and restore only to a new disposable database:

```powershell
uv run python scripts/database_backup.py backup --output D:\forgestruct-backups\forgestruct.dump
uv run python scripts/database_backup.py verify D:\forgestruct-backups\forgestruct.dump
uv run python scripts/database_backup.py restore D:\forgestruct-backups\forgestruct.dump --target-database forgestruct_restore_m11_verify --confirm-disposable-target
```

Storage reconciliation is read-only by default: `docker compose exec -T api python scripts/storage_write_intent_inventory.py`. Recording orphan intents or deleting eligible stale objects requires separate explicit flags; review the printed candidates first. Test restart recovery with disposable files and tasks, and never run restore/reconciliation tests against a production project or data volume.
