# ForgeStruct

**Universal File Intelligence & Transformation Platform**

ForgeStruct is a modular backend platform for acquiring, registering, understanding, processing, and eventually transforming digital files through a consistent and extensible architecture.

The project is being developed incrementally, with an emphasis on reliable file handling, deterministic processing, durable state, explicit contracts, and production-conscious engineering.

## Vision

Turn complicated, unstructured, or poorly organized digital files into understandable, structured, maintainable, and useful outputs.

ForgeStruct aims to provide a unified foundation for file intelligence across documents, code, data, archives, and other supported formats.

## Current Capabilities

The following capabilities are implemented in the current codebase.

### File Management

- Multipart file upload through the API.
- Durable file staging.
- File registration with idempotency support.
- Content integrity verification using SHA-256.
- Durable registration operations with worker claims, leases, retries, and fencing.
- File asset lifecycle management.
- Local filesystem storage backend.
- Storage abstraction designed for additional backends.
- File registration status and asset retrieval endpoints.
- Password-based authentication with Argon2id hashes and signed bearer tokens.
- Workspace membership roles enforced on project, file, registration, processing, and extraction APIs.

### File Intelligence

- Content-based file format detection.
- Detection based on file signatures rather than filenames alone.
- Initial format recognition for PDF, ZIP, PNG, JPEG, GIF, and unknown content.

### Transformations

- Registry-backed, deterministic XLSX → CSV, CSV → JSON, and JSON → CSV transformations.
- Project-scoped capability discovery and authorized execution through durable processing operations.
- Configurable, bounded CSV/JSON parsing and serialization, with output validation, provenance, preview where supported, and download.
- Original uploaded assets remain unchanged; generated outputs are published through the storage abstraction.

### PDF Intelligence

- PDF content validation.
- PDF metadata extraction.
- Page count extraction.
- Per-page text extraction.
- Normalized extraction result contracts.
- Persistent extraction records in PostgreSQL.
- Persistent per-page extraction content.
- API endpoints for processing and retrieving registered PDF assets.
- Integration coverage for the complete upload-to-extraction lifecycle.
- Child-process PDF parsing with configurable input, page, output-text, and wall-time limits.

### Operations and Security

- Separate liveness and dependency-aware readiness endpoints.
- Platform-operator-only aggregate operation metrics for retries, pending age, execution duration, and expired leases.
- Request/correlation IDs and allowlisted structured lifecycle logs.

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
| Password hashing and access tokens | pwdlib (Argon2id) and PyJWT |
| Storage | Local filesystem with storage abstraction |
| Dependency management | uv |
| Containerization | Docker and Docker Compose |
| Testing | Pytest |
| Linting | Ruff |
| Static type checking | mypy |

## Architecture

ForgeStruct follows a modular monolith architecture.

The backend separates responsibilities into:

- **API layer:** HTTP endpoints and request/response contracts.
- **Service layer:** Application workflows and business operations.
- **Domain models:** Durable entities and lifecycle state.
- **Storage layer:** Storage backend protocols and implementations.
- **Staging layer:** Durable temporary file acquisition and validation.
- **Worker layer:** Background registration processing.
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
- Recoverable background operations.

## File Management API

### Upload a file

```http
POST /projects/{project_id}/files
```

Accepts a multipart upload using the `upload` field.

The endpoint also supports:

- `Idempotency-Key` header.
- Optional `ingestion_batch_id`.
- Configured maximum upload size.
- Durable staging before registration admission.

Registration admission creates a durable operation. A separate registration worker processes eligible operations and publishes files to permanent storage.

### Retrieve registration status

```http
GET /projects/{project_id}/file-registrations/{operation_id}
```

Returns the registration operation's current status and relevant metadata.

### Retrieve a registered file

```http
GET /files/{file_asset_id}
```

Returns public file asset metadata without exposing internal storage keys or backend details.

## PDF Processing API

### Create an extraction

```http
POST /files/{file_asset_id}/pdf-extraction
```

Processes an existing registered file asset and persists its extraction result.

The asset must be in the `AVAILABLE` state.

### Retrieve an extraction

```http
GET /files/{file_asset_id}/pdf-extraction
```

Returns persisted extraction metadata and per-page text.

Relevant response outcomes include:

| Status | Meaning |
|---|---|
| 201 | Extraction created successfully |
| 404 | File asset or extraction not found |
| 409 | Asset unavailable or extraction already exists |
| 415 | Unsupported document format |
| 422 | Invalid, encrypted, or unprocessable PDF |

## Development Setup

### Prerequisites

- Python 3.12
- uv
- Docker Desktop
- Node.js and npm
- Git

### Configure and install

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Keep the existing `.env` if you already have one. For a new local database, replace the `CHANGE_ME` values and set `DATABASE_URL` to use the same URL-safe password as `POSTGRES_PASSWORD`. Set `SECRET_KEY` to a non-placeholder random value. Do not point these commands at a production or shared database. The Compose database and Redis use persistent named volumes; stopping the services does not remove local data.

Install the Python and frontend dependencies from the repository root:

```powershell
uv sync
npm --prefix apps\web ci
```

### Start PostgreSQL and Redis

```powershell
docker compose --env-file .env -f infrastructure\docker\docker-compose.yml up -d
docker compose --env-file .env -f infrastructure\docker\docker-compose.yml ps
```

The services bind to `127.0.0.1:5432` and `127.0.0.1:6379`. Confirm both report healthy before continuing.

### Migrate and bootstrap an owner

Use a PowerShell terminal at the repository root. The migration command changes the configured database schema, so verify `DATABASE_URL` first:

```powershell
uv run alembic upgrade head
```

When using local filesystem storage, initialize the configured storage and staging directories (this uses the paths from `.env`):

```powershell
uv run python -c 'from pathlib import Path; from backend.app.core.config import get_settings; s = get_settings(); Path(s.storage_local_path).mkdir(parents=True, exist_ok=True); Path(s.staging_local_path).mkdir(parents=True, exist_ok=True)'
```

On a new local database, create the initial owner and workspace once. Substitute a local development password of at least 12 characters; do not reuse a production password:

```powershell
$env:BOOTSTRAP_EMAIL = 'owner@example.test'
$env:BOOTSTRAP_PASSWORD = 'replace-with-a-long-local-password'
$env:BOOTSTRAP_WORKSPACE_NAME = 'My Workspace'
uv run python -m scripts.bootstrap_owner
Remove-Item Env:BOOTSTRAP_EMAIL, Env:BOOTSTRAP_PASSWORD, Env:BOOTSTRAP_WORKSPACE_NAME
```

This is a one-time command and is not safe to repeat for the same email. It creates an owner and an empty workspace; after logging in, use **Create a project** on the workspace’s Projects page to start uploading files.

### Run the backend and workers

Keep each process in its own PowerShell terminal, opened at the repository root. In the first terminal, start FastAPI:

```powershell
uv run uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

The API is at `http://127.0.0.1:8000`; its interactive API documentation is at `http://127.0.0.1:8000/docs`.

Start the registration worker in a second terminal:

```powershell
uv run python -m backend.app.workers.registration
```

Start the processing worker in a third terminal. Keep both workers running for upload registration, extraction, and XLSX-to-CSV work:

```powershell
uv run python -m backend.app.workers.processing
```

### Run the React frontend

In a fourth terminal at the repository root:

```powershell
npm --prefix apps\web run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` in your browser and sign in with the bootstrapped owner credentials. Vite proxies `/api/*` to `http://127.0.0.1:8000/*` and strips the `/api` prefix; the frontend and API therefore use the same browser origin during development. To use a different backend address, set `API_PROXY_TARGET` in the frontend process environment before starting Vite.

The normal workspace journey is: sign in → open the workspace → create/open a project → upload a supported file → follow registration/processing status → open extraction results or search completed extractions. XLSX export is available from a completed workbook extraction. Background status will not advance unless both worker processes are running. Health endpoints are `http://127.0.0.1:8000/health/live` and `http://127.0.0.1:8000/health/ready`.

The Operations navigation item requires the separate platform-operator capability; workspace ownership does not grant it. To grant the local owner access, run this once from the repository root after user bootstrap, with the API stopped only if your environment requires exclusive database access:

```powershell
$env:PLATFORM_OPERATOR_EMAIL = 'owner@example.test'
uv run python -m scripts.provision_platform_operator
Remove-Item Env:PLATFORM_OPERATOR_EMAIL
```

Stop the API, workers, and Vite with `Ctrl+C`. Stop only the local dependencies with `docker compose --env-file .env -f infrastructure\docker\docker-compose.yml down`; do not add `-v` unless you deliberately want to delete the local database and Redis data. For initial setup, authentication, workspace roles, health, metrics, and file-processing limits, see [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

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

**Current implementation:** Sprint 9 — Authentication, workspace authorization, observability, and bounded PDF processing are implemented. Hard PDF memory/CPU isolation and self-service identity features remain deferred.

### Completed engineering work

- Backend and database foundation.
- File acquisition and durable staging.
- Idempotent registration admission.
- Durable registration lifecycle and worker infrastructure.
- Permanent storage publication and recovery handling.
- File asset retrieval API.
- Content-based format detection.
- PDF extraction engine.
- Storage-backed PDF asset processing.
- Persistent PDF extraction records and page content.
- PDF extraction creation and retrieval APIs.
- End-to-end PDF lifecycle integration coverage.

### Current verification

**Last verified:** 2026-12-06, Windows x64, Python 3.12.14.

| Check | Result |
|---|---|
| Focused PDF extraction, parser lifecycle, API/lifecycle integration tests | 37 passed (12.78s, exit 0) |
| API lifespan and processing-worker shutdown tests | 14 passed (0.64s, exit 0) |
| Full pytest suite | 567 passed, 16 skipped, 0 failed (252.98s, exit 0) |
| `ruff check backend tests` | Passed (exit 0) |
| `ruff format --check` on the four edited Python files | Passed (exit 0) |
| `ruff format --check backend tests` | Not clean (exit 1): four other files require formatting; see below |
| `mypy backend` | Passed (77 source files, exit 0) |
| `alembic current` | `c3f1978a4d21 (head)` (exit 0) |
| `alembic check` | No new upgrade operations detected (exit 0) |
| `git diff --check` | Passed (exit 0; Git emitted only the `uv.lock` LF-to-CRLF warning) |

All 16 skips were Windows-specific symbolic-link creation checks: 11 in `tests/unit/staging/test_local.py`, one in `tests/unit/storage/test_copy_to.py`, and four in `tests/unit/storage/test_local.py`. No other skips were reported. The repository-wide format check identified `backend/app/models/pdf_extraction.py`, `backend/app/services/pdf_extraction_persistence.py`, `backend/app/services/pdf_processing.py`, and `tests/integration/test_pdf_processing_integration.py`; these unrelated files were not reformatted. Formatting on the four Python files edited for this remediation passed.

The focused checks overlap with the full-suite result. Alembic checks were read-only; no migration or migration downgrade/re-upgrade was performed. No OS-level PDF memory/CPU isolation or sandbox is claimed; see [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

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
