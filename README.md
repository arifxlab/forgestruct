
# ForgeStruct

**Universal File Intelligence & Transformation Platform**

ForgeStruct is a modular backend platform for acquiring, registering, understanding, processing, and eventually transforming digital files through a consistent and extensible architecture.

The project is being developed incrementally, with an emphasis on reliable file handling, deterministic processing, durable state, explicit contracts, and production-conscious engineering.

## Vision

Turn complicated, unstructured, or poorly organized digital files into understandable, structured, maintainable, and useful outputs.

ForgeStruct aims to provide a unified foundation for file intelligence across documents, code, data, archives, and other supported formats.

## Current Capabilities

The following capabilities have implementation foundations in the current codebase.

### File Management

- File acquisition and staging.
- Durable file registration.
- Content integrity verification.
- File asset lifecycle management.
- Local filesystem storage backend.
- Storage abstraction designed for additional backends.
- Durable registration operations with worker claims, leases, retries, and fencing.

### File Intelligence

- Content-based file format detection.
- Detection based on file signatures rather than filenames alone.
- Initial format recognition for PDF, ZIP, PNG, JPEG, GIF, and unknown content.

### PDF Intelligence

- PDF content validation.
- PDF metadata extraction.
- Page count extraction.
- Per-page text extraction.
- Normalized extraction result contracts.
- Persistent extraction records in PostgreSQL.
- Persistent per-page extraction content.
- API endpoint for processing registered PDF assets.
- Integration testing of the extraction and persistence workflow.

PDF processing currently targets text-based extraction. OCR, scanned-document recognition, embeddings, and additional document formats are not yet implemented.

## Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI |
| Data validation | Pydantic |
| Database | PostgreSQL |
| ORM | SQLAlchemy |
| Database migrations | Alembic |
| Cache and infrastructure | Redis |
| PDF extraction | pypdf |
| Storage | Local filesystem with storage abstraction |
| Dependency management | uv |
| Containerization | Docker and Docker Compose |
| Testing | Pytest |
| Linting | Ruff |
| Static type checking | mypy |

## Architecture

ForgeStruct initially follows a modular monolith architecture.

The backend separates responsibilities into:

- **API layer:** HTTP endpoints and request/response contracts.
- **Service layer:** Application workflows and business operations.
- **Domain models:** Durable entities and lifecycle state.
- **Storage layer:** Storage backend protocols and implementations.
- **Database layer:** SQLAlchemy models, sessions, and Alembic migrations.
- **Processing layer:** Format detection and format-specific extraction.

The architecture prioritizes:

- Explicit contracts between components.
- Separation of business logic and infrastructure.
- Non-destructive handling of original files.
- Deterministic processing without mandatory AI dependencies.
- Durable state in PostgreSQL.
- Storage backend independence.
- Testable application services.

## PDF Processing API

The initial PDF processing endpoint is:

```http
POST /files/{file_asset_id}/pdf-extraction
```

The endpoint processes an existing registered file asset and returns its persisted extraction result.

The asset must be in the `AVAILABLE` state.

Relevant response outcomes include:

| Status | Meaning |
|---|---|
| 201 | Extraction created successfully |
| 404 | File asset not found |
| 409 | Asset unavailable or extraction already exists |
| 415 | Unsupported document format |
| 422 | Invalid, encrypted, or unprocessable PDF |

## Development Setup

### Prerequisites

- Python 3.12
- uv
- Docker Desktop
- Git

### Initialize the environment

```powershell
uv sync
```

Start the infrastructure services:

```powershell
docker compose up -d
```

Apply database migrations:

```powershell
uv run alembic upgrade head
```

### Run the application

```powershell
uv run uvicorn backend.app.main:app --reload
```

The API documentation is available at:

```text
http://127.0.0.1:8000/docs
```

### Development checks

Run linting:

```powershell
uv run ruff check backend tests
```

Run static type checking:

```powershell
uv run mypy backend
```

Run the test suite:

```powershell
uv run pytest -v
```

Check database migration consistency:

```powershell
uv run alembic check
```

## Project Status

**Current implementation:** Sprint 6 — PDF Intelligence vertical slice.

### Completed engineering work

- Backend and database foundation.
- File acquisition, staging, and registration foundations.
- Durable registration lifecycle and worker infrastructure.
- Content-based format detection.
- PDF extraction engine.
- Storage-backed PDF asset processing.
- Persistent PDF extraction records and page content.
- PDF processing API.
- Unit and integration coverage for the PDF workflow.

### Current verification

The latest full regression run reported:

- 339 passed.
- 16 skipped.
- 0 failed.

The skipped tests are associated with symbolic-link operations unavailable in the Windows test environment.

Ruff and mypy also passed during the latest full verification.

Sprint 6 remains in closeout until documentation, repository verification, and its commit/push are complete.

## Roadmap

The next development increments will expand ForgeStruct beyond its initial PDF extraction capability.

Planned areas include:

- Additional document formats.
- More comprehensive extraction contracts.
- Transformation workflows.
- Asynchronous processing for document workloads.
- AI-assisted interpretation.
- Search and retrieval.
- Security, reliability, and production readiness.

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for milestone details.

## Engineering Principles

- Build working capabilities incrementally.
- Prefer simple, explicit architecture over premature abstraction.
- Keep original files immutable.
- Validate untrusted file content.
- Make failures observable and actionable.
- Persist important application state.
- Test real workflows, not only isolated functions.
- Introduce AI where it provides measurable value.
- Avoid unnecessary infrastructure and premature microservices.

## Documentation

Engineering documentation is maintained in [`docs/`](docs/).

## License

Proprietary. All rights reserved unless otherwise stated.
