
# ForgeStruct Testing Strategy

**Version:** 0.4
**Last Updated:** 2026-12-03
**Status:** Active Development

## 1. Purpose

This document defines how ForgeStruct is tested and verified.

The testing strategy prioritizes:

- Correct business behavior.
- Database integrity.
- File lifecycle correctness.
- Storage safety.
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

## 3. Test Organization

Tests are organized by testing scope and application responsibility.

```text
tests/
├── unit/
│   ├── api/
│   ├── services/
│   ├── storage/
│   └── ...
├── integration/
│   └── test_pdf_processing_integration.py
└── ...
```

The tree is representative. The actual repository may contain additional test modules and fixtures.

### Unit Tests

Unit tests verify individual components in isolation.

Examples:

- File format detection.
- PDF extraction validation.
- Storage operations.
- Asset availability checks.
- Persistence error handling.
- API exception mapping.

External dependencies should be replaced with controlled fixtures or mocks when isolation is appropriate.

### Integration Tests

Integration tests verify interactions between multiple real application components.

Examples:

- File registration with storage.
- Storage retrieval and PDF extraction.
- PDF extraction and database persistence.
- Database relationship behavior.

Integration tests should exercise meaningful workflows rather than merely repeat unit-test assertions.

## 4. Test Environment

ForgeStruct uses:

- Python 3.12.
- uv for environment and dependency management.
- PostgreSQL for relational persistence.
- Redis for coordination and worker infrastructure.
- Docker Compose for local infrastructure.

Install project dependencies:

```powershell
uv sync
```

Start infrastructure:

```powershell
docker compose up -d
```

Apply database migrations:

```powershell
uv run alembic upgrade head
```

Run the test suite:

```powershell
uv run pytest -v
```

The test environment must use configuration appropriate for testing. Tests should not depend on production data or production storage.

## 5. Code Quality Checks

### Ruff

Run:

```powershell
uv run ruff check backend tests
```

Ruff verifies configured linting rules.

Expected result:

```text
All checks passed!
```

### mypy

Run:

```powershell
uv run mypy backend
```

mypy verifies static typing across the backend source.

Expected result:

```text
Success: no issues found
```

### Git Diff Validation

Before committing:

```powershell
git diff --check
```

This checks for whitespace errors in the current diff.

A Git message about LF being replaced by CRLF in `uv.lock` is a line-ending warning, not necessarily a whitespace failure.

## 6. Database Migration Verification

Apply migrations:

```powershell
uv run alembic upgrade head
```

Inspect the current revision:

```powershell
uv run alembic current
```

Verify that SQLAlchemy metadata and migration history agree:

```powershell
uv run alembic check
```

Expected clean result:

```text
No new upgrade operations detected.
```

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

Storage operations should preserve the integrity of existing stored objects.

Windows-specific test limitations should be distinguished from application failures. For example, symbolic-link tests may be skipped when the operating system or test environment cannot create symbolic links.

## 8. PDF Extraction Testing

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

## 9. PDF Asset Extraction Testing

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

## 10. PDF Persistence Testing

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

## 11. PDF API Testing

The PDF API tests use FastAPI's `TestClient` and controlled service dependencies.

The endpoint is:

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

## 12. PDF Integration Workflow

The PDF integration test exercises the actual processing workflow.

It verifies the following sequence:

```text
Generate PDF Fixture
       |
       v
Stage and Register File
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

This test provides end-to-end coverage of the current PDF vertical slice without requiring an external document or AI provider.

## 13. Running Focused Tests

Run storage tests:

```powershell
uv run pytest -v tests/unit/storage
```

Run PDF extraction API tests:

```powershell
uv run pytest -v tests/unit/test_pdf_extraction_api.py
```

Run PDF asset extraction tests:

```powershell
uv run pytest -v tests/unit/services/test_pdf_asset_extraction.py
```

Run PDF integration tests:

```powershell
uv run pytest -v tests/integration/test_pdf_processing_integration.py
```

Run the complete suite:

```powershell
uv run pytest -v
```

Focused tests are useful during development. The full suite remains the regression gate before a sprint is considered complete.

## 14. Current Verification Baseline

**Sprint 6 regression baseline:**

| Check | Result |
|---|---|
| Ruff | Passed |
| mypy | Passed |
| pytest | 339 passed |
| pytest skipped | 16 |
| pytest failed | 0 |
| Alembic current | `49972ecf9ff8` |
| Alembic migration check | No new upgrade operations detected |

The 16 skipped tests are associated with symbolic-link creation limitations in the Windows test environment.

The full regression suite passed before the final API status-constant cleanup. The focused PDF API suite was rerun after that cleanup and passed all 8 tests.

This baseline records the observed verification results; it does not replace rerunning relevant checks after future code changes.

## 15. Test Quality Guidelines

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

## 16. Sprint Completion Gate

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

## 17. Future Testing Coverage

Future milestones should add tests for:

- Additional document formats.
- Transformation pipelines.
- Background processing and worker recovery.
- Retry and lease expiration behavior.
- AI provider failures.
- Embedding generation.
- Retrieval correctness.
- Authentication and authorization.
- Resource limits and security boundaries.
- Production storage providers.

New testing requirements should evolve alongside implemented capabilities rather than being treated as proof that planned features already exist.
