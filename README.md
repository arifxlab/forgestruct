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
- Authenticated original-content retrieval with SHA-256 verification, no-store headers, and deleted-asset revocation.
- Password-based authentication with Argon2id hashes and signed bearer tokens.
- Workspace membership roles enforced on project, file, registration, processing, and extraction APIs.

### File Intelligence

- Content-based file format detection.
- Detection based on file signatures rather than filenames alone.
- Initial format recognition for PDF, ZIP, PNG, JPEG, GIF, and unknown content.

### Transformations

- Registry-backed deterministic transformations: XLSX → CSV, CSV → JSON, JSON → CSV, CSV → XLSX, JSON → XLSX, XLSX → JSON, JSON → HTML, and CSV → HTML.
- Project-scoped capability discovery and authorized, idempotent execution through the shared PostgreSQL processing-operation lifecycle.
- Bounded parsing, source checksum verification, output-format validation, provenance, and safe output downloads.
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

### Optional AI Intelligence

- Provider-independent, structured AI analysis with Gemini as the first adapter.
- File intelligence, project structure explanation, and non-executable reconstruction planning.
- Only project-selected sources and bounded deterministic evidence are used; small, whitelisted text/config files may contribute a checksum-verified UTF-8 excerpt.
- Analysis runs through the existing PostgreSQL-backed processing worker and respects leases, fencing, retries, and project authorization.
- `AI_PROVIDER=none` is the default and requires no provider key; deterministic extraction, transformations, and inventory continue unchanged.

AI output distinguishes observed facts, inferences, recommendations, evidence references, confidence, and limitations. Uploaded content is untrusted data, output is advisory, and generated code or commands are never executed.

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
- **Worker layer:** Background registration and durable processing operations.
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

## Transformation API

Discover transformations available for a project's file format with `GET /projects/{project_id}/transformation-capabilities?source_format={format}`. Submit any discovered capability through `POST /files/{file_asset_id}/transformations` with an `Idempotency-Key` and a JSON body containing `transformation_identifier`, optional `options`, and the `worksheet_id` required only by XLSX → CSV. The API returns `202 Accepted`; use `GET /files/{file_asset_id}/transformations/{transformation_id}` to follow the shared operation status and output metadata, then download a completed result from `/content`. See [`docs/TRANSFORMATIONS.md`](docs/TRANSFORMATIONS.md) for pair semantics, limits, and examples.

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

## Optional AI Analysis

AI capabilities are available through authenticated `GET /ai/capabilities`. Workspace writers submit `POST /ai/projects/{project_id}/ai-analyses` with an `analysis_type` (`file_intelligence`, `project_intelligence`, or `reconstruction_plan`) and selected project file IDs; supply an `Idempotency-Key` to make request retries safe. Read-authorized project members can list results at `GET /ai/projects/{project_id}/ai-analyses` and retrieve a result by ID. The platform-operator-only `GET /ai/platform/diagnostics` reports provider configuration without exposing credentials.

Set `AI_PROVIDER=none` for the default AI-disabled mode; no AI credential is needed and deterministic processing remains available. To enable Gemini, configure `AI_PROVIDER=gemini` and provide `GEMINI_API_KEY` through an environment/secret manager. A missing key leaves the application running and reports AI as unavailable. Request, input, file excerpt, output, concurrency, file count, and per-project daily request limits are configurable; see [`docs/OPERATIONS.md`](docs/OPERATIONS.md). Never commit provider credentials.

## Development Setup

### Prerequisites

- Python 3.12.x (the repository pins 3.12.14 through `.python-version`)
- uv
- Docker Desktop
- Node.js 22.12+ (22.x) or 24.x, with npm
- Git

### Configure and install

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Keep the existing `.env` if you already have one. For a new local database, replace the `CHANGE_ME` values and set `DATABASE_URL` to use the same URL-safe password as `POSTGRES_PASSWORD`. Set `SECRET_KEY` to a non-placeholder random value. Do not point these commands at a production or shared database. The Compose database and Redis use persistent named volumes; stopping the services does not remove local data.

Install the Python and frontend dependencies from the repository root:

```powershell
uv sync --locked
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
uv run ruff format --check backend tests
```

Run static type checking:

```powershell
uv run mypy backend
```

Run the test suite:

```powershell
uv run pytest -v
npm --prefix apps\web test
npm --prefix apps\web run build
npm --prefix apps\web run check:api
```

Check database migration consistency:

```powershell
uv run alembic check
```

## Project Status

**Acceptance status:** M0–M12 remain in final acceptance before M13. The latest code-bearing baseline is PR #53 (`f2f22f2`); PR #52 (`4ebcb4c`) was a documentation-only merge. The core worker/runtime baseline remains PR #37 (`3356557`), and the acceptance matrix records **7 PASS / 6 PARTIAL / 0 NOT VERIFIED** milestones. PR #44 adds browser evidence for all eight registered transformations, PR #47 adds owner TXT search, PR #49 verifies viewer search access/revocation denial, PR #51 adds operator-protected Prometheus export, and PR #53 adds opt-in local reconciliation. CI tests the periodic runner and backup quiescence but does not start the long-running maintenance service; production scheduling and alerting remain open. M13 has not started and must not start until all original M0–M12 criteria pass with appropriate evidence.

PR #53 main run [51950545612](https://github.com/arifxlab/forgestruct/actions/runs/51950545612) passed all seven jobs, including backend inventory and backup-guard tests. PR #51 main run [51946301932](https://github.com/arifxlab/forgestruct/actions/runs/51946301932) passed all seven exporter checks; PR #49 verifies viewer search/revocation; PR #47 verifies owner TXT search; PR #44 covers all eight transformations. PR #52 main run [51948095994](https://github.com/arifxlab/forgestruct/actions/runs/51948095994) passed all seven jobs as a documentation-only recheck. Neither the optional maintenance daemon nor production scraping/alerting was deployed. Earlier PR #41 browser checks cover viewer-role reads/writes, membership removal, post-revocation 404s, and TXT purge. See the [M0–M12 acceptance matrix](docs/M0_M12_ACCEPTANCE_MATRIX.md) for milestone verdicts and remaining criteria.

### Completed engineering work

- Backend and database foundation.
- File acquisition and durable staging.
- Idempotent registration admission.
- Durable registration lifecycle and worker infrastructure.
- Permanent storage publication and recovery handling.
- File asset retrieval API.
- Authenticated original file-content retrieval with post-deletion access revocation.
- Content-based format detection.
- PDF extraction engine.
- Storage-backed PDF asset processing.
- Persistent PDF extraction records and page content.
- PDF extraction creation and retrieval APIs.
- End-to-end PDF lifecycle integration coverage.
- Deterministic DOCX, XLSX, CSV, and TXT extraction and project inventory.
- Durable transformations and PostgreSQL-backed worker lifecycle with leases, fencing, retries, and recovery.
- Operator-protected Prometheus exposition for bounded operation and worker aggregates; production scraping and alerting remain operator work.
- Authenticated browser CI covering all eight registered transformation pairs and persisted output workflows.
- Authenticated project-scoped TXT search browser coverage for owners and viewers, including 404 denial after membership revocation.
- Optional provider-independent Gemini AI analysis with structured evidence, authenticated APIs, and project-files UI.
- Linux parser/transformation process isolation and logical project/aggregate persistent-storage plus staging-reservation quotas.
- Opt-in Compose maintenance profile for scheduled local size reconciliation and age-gated orphan cleanup, guarded by filesystem gates and the coordinated-backup quiescence check.
- Coordinated database/storage/staging backup sets with disposable restore verification in CI.
- S3-compatible backup-set publication/download verified against an isolated emulator; production bucket/KMS policy remains operator-managed.
- Dry-run-first retention pruning for verified backup sets with a configurable minimum keep count.

### Current verification

**Application-runtime baseline:** PR #37 (`3356557b9ded82a36ea8381654aa44c2e4260291`); PRs #41, #44, #47, and #49 add browser acceptance coverage, PR #51 adds Prometheus export, and PR #53 adds the opt-in reconciliation runner. PRs #42, #45, #46, #48, #50, and #52 reconcile documentation. PR #53 main run [51950545612](https://github.com/arifxlab/forgestruct/actions/runs/51950545612) passed all seven jobs including backend inventory and backup-guard tests; the maintenance daemon itself was not started. PR #51 main run [51946301932](https://github.com/arifxlab/forgestruct/actions/runs/51946301932) passed exporter tests; PR #44 main run [51933848348](https://github.com/arifxlab/forgestruct/actions/runs/51933848348) verified all eight transformation pairs; PR #47 main run [51938766777](https://github.com/arifxlab/forgestruct/actions/runs/51938766777) verified owner TXT search; PR #49 main run [51942287921](https://github.com/arifxlab/forgestruct/actions/runs/51942287921) verified viewer search access and denial after membership revocation. PR #52 main run [51948095994](https://github.com/arifxlab/forgestruct/actions/runs/51948095994) passed all seven jobs on a documentation-only merge. Earlier checks also verify viewer file read/write controls, membership removal, post-revocation denials, TXT purge, CSV Linux sandbox and PostgreSQL processing, coordinated restore, backup retention, and S3-compatible emulator transport. Production scheduling, scraping, alerting, external retention, and physical-volume enforcement remain unverified.

These are bounded automated checks, not production certification. The matrix records which workflows remain partial or blocked, including worker supervision, public HTTPS, broader cross-account browser acceptance, off-host backup/retention, representative performance, independent held-out reconstruction adjudication, and container-escape/security certification. A main-branch CI pass does not imply 100% M0–M12 acceptance.

S3 transport CI is emulator-only; real cloud credentials, bucket policies, KMS, object versioning/lifecycle, and off-host production restore remain unverified.

## Roadmap

M13 is out of scope and has not started. Complete all original M0–M12 acceptance requirements, including unresolved operational and external criteria, before beginning M13. See [`docs/M0_M12_ACCEPTANCE_MATRIX.md`](docs/M0_M12_ACCEPTANCE_MATRIX.md) and [`docs/ROADMAP.md`](docs/ROADMAP.md) for the current verdicts and remaining work.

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
