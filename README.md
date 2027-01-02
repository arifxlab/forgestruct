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
- Format recognition for PDF, DOCX, XLSX and related spreadsheet packages, plain text, ZIP, PNG, JPEG, GIF, and unknown content.
- A clear answer for damaged and disguised files, such as a program that carries a PDF marker.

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

PDF processing currently targets text-based extraction. OCR, scanned-document recognition, and embeddings are not yet implemented. Extraction supports PDF, DOCX, XLSX, CSV, and TXT.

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
- Optional `ingestion_batch_id` and `relative_path` for multi-file and folder uploads.
- Malware scanning with quarantine, and format identification from the content.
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

The commands below work unchanged in PowerShell and in a Linux or macOS shell, except where a separate version is shown. The `Clean checkout setup` CI jobs run them on fresh GitHub-hosted Linux and Windows machines, without dependency caches. The Windows job covers everything that does not need Docker. macOS is not tested.

### Prerequisites

- uv, which installs the Python 3.12.14 pinned in `.python-version` if it is missing
- Docker Desktop, or Docker Engine with the Compose plugin
- Node.js 22.12+ (22.x) or 24.x, with npm
- Git
- On Linux, `libseccomp2` (`sudo apt-get install libseccomp2` on Debian or Ubuntu) and a kernel with Landlock. The parsers refuse to run without their sandbox.

### Configure and install

Run every command from the repository root. Create `.env` once, and keep the existing file if you already have one:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

```bash
[ -f .env ] || cp .env.example .env
```

The example values work as they are for local development only. If you change `POSTGRES_PASSWORD`, use a URL-safe value and put the same one in `DATABASE_URL`. If port 5432 or 6379 is already in use, change `POSTGRES_PORT` or `REDIS_PORT` and the matching ports in `DATABASE_URL`, `REDIS_URL`, `CELERY_BROKER_URL`, and `CELERY_RESULT_BACKEND`. Do not point these commands at a production or shared database.

Install the locked Python and frontend dependencies:

```powershell
uv sync --locked
npm --prefix apps/web ci
```

### Start PostgreSQL and Redis

```powershell
docker compose --env-file .env -f infrastructure/docker/docker-compose.dev.yml up -d --wait
```

The command returns when both services are healthy. They bind to `127.0.0.1` only and store their files in named volumes, which stopping them does not remove. CI restarts both services and checks that the PostgreSQL data is still there and that the application reconnects to Redis. It does not check that individual Redis keys survive. The full container stack in `docker-compose.yml` needs more settings; see [`docs/M11_PRODUCTION_READINESS.md`](docs/M11_PRODUCTION_READINESS.md).

### Migrate and bootstrap an owner

The migration command changes the configured database schema, so verify `DATABASE_URL` first:

```powershell
uv run alembic upgrade head
```

Create the local storage and staging directories from the paths in `.env`:

```powershell
uv run python -c 'from pathlib import Path; from backend.app.core.config import get_settings; s = get_settings(); Path(s.storage_local_path).mkdir(parents=True, exist_ok=True); Path(s.staging_local_path).mkdir(parents=True, exist_ok=True)'
```

On a new local database, create the initial owner and workspace once. Substitute a local development password of at least 12 characters; do not reuse a production password. In PowerShell:

```powershell
$env:BOOTSTRAP_EMAIL = 'owner@example.test'
$env:BOOTSTRAP_PASSWORD = 'replace-with-a-long-local-password'
$env:BOOTSTRAP_WORKSPACE_NAME = 'My Workspace'
uv run python -m scripts.bootstrap_owner
Remove-Item Env:BOOTSTRAP_EMAIL, Env:BOOTSTRAP_PASSWORD, Env:BOOTSTRAP_WORKSPACE_NAME
```

In a Linux or macOS shell:

```bash
export BOOTSTRAP_EMAIL='owner@example.test'
export BOOTSTRAP_PASSWORD='replace-with-a-long-local-password'
export BOOTSTRAP_WORKSPACE_NAME='My Workspace'
uv run python -m scripts.bootstrap_owner
unset BOOTSTRAP_EMAIL BOOTSTRAP_PASSWORD BOOTSTRAP_WORKSPACE_NAME
```

This is a one-time command and is not safe to repeat for the same email. It creates an owner and an empty workspace; after logging in, use **Create a project** on the workspace’s Projects page to start uploading files.

### Run the backend and workers

Keep each process in its own terminal, opened at the repository root. In the first terminal, start FastAPI:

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

### Start the validation broker for reconstruction

Uploads, extraction, and transformations work without this step. **Reconstruction needs it:** every rebuilt project is checked in an isolated container, and the validation broker starts that container. Without the broker a run stops at the validation stage with `GENERATED_VALIDATION_BROKER_UNAVAILABLE`, and no project is published.

These commands are for Linux, macOS, or WSL 2, because the broker accepts only a local Unix Docker socket. CI runs them on Linux; macOS and WSL 2 are not tested. Build the image of the isolated checks, create a token, and give the broker its name on this machine:

```bash
docker build --file infrastructure/docker/Dockerfile.validation-executor --tag forgestruct-validation-executor:local .
mkdir -p -m 700 "$HOME/.forgestruct-validation"
uv run python -c 'import secrets; print(secrets.token_urlsafe(48))' > "$HOME/.forgestruct-validation/validation_broker_token"
chmod 600 "$HOME/.forgestruct-validation/validation_broker_token"
grep -q validation-broker /etc/hosts || echo '127.0.0.1 validation-broker' | sudo tee -a /etc/hosts
```

The directory must contain nothing but the token file. Start the broker in its own terminal:

```bash
export VALIDATION_BROKER_TOKEN_FILE="$HOME/.forgestruct-validation/validation_broker_token"
export VALIDATION_EXECUTOR_IMAGE="$(docker image inspect --format '{{.Id}}' forgestruct-validation-executor:local)"
uv run uvicorn backend.app.validation.broker_server:app --host 127.0.0.1 --port 8081
```

Stop the processing worker, and start it again with the address and the token of the broker:

```bash
export VALIDATION_BROKER_URL='http://validation-broker:8081'
export VALIDATION_BROKER_TOKEN_FILE="$HOME/.forgestruct-validation/validation_broker_token"
uv run python -m backend.app.workers.processing
```

After an update of ForgeStruct, build the image again and restart the broker with the new image ID. An older image uses an older set of checks, and its results are refused. The broker can control Docker on this machine, so never bind it to another address than `127.0.0.1`. The container stack in `docker-compose.yml` has its own broker; [`docs/OPERATIONS.md`](docs/OPERATIONS.md#isolated-reconstruction-validation-m125) describes its setup, the limits, and [what to do when a run fails](docs/OPERATIONS.md#when-a-reconstruction-run-fails).

### Run the React frontend

In a fourth terminal at the repository root:

```powershell
npm --prefix apps/web run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` in your browser and sign in with the bootstrapped owner credentials. Vite proxies `/api/*` to `http://127.0.0.1:8000/*` and strips the `/api` prefix; the frontend and API therefore use the same browser origin during development. To use a different backend address, set `API_PROXY_TARGET` in the frontend process environment before starting Vite.

The normal workspace journey is: sign in → open the workspace → create/open a project → upload a supported file → follow registration/processing status → open extraction results or search completed extractions. XLSX export is available from a completed workbook extraction. Background status will not advance unless both worker processes are running. Reloading the browser page ends the session: sign in again, and the same page opens. [Sessions](docs/OPERATIONS.md#sessions) explains why. Health endpoints are `http://127.0.0.1:8000/health/live` and `http://127.0.0.1:8000/health/ready`.

To check the whole setup, set `CHECK_EMAIL` and `CHECK_PASSWORD` to the owner credentials and run this in another terminal. It signs in through the web proxy, creates a project, uploads a text file, and waits for both workers to process it:

```powershell
uv run python scripts/check_local_setup.py
```

If the validation broker runs, also set `CHECK_RECONSTRUCTION` to `1`. The script then rebuilds a small page and downloads the result.

The Operations navigation item requires the separate platform-operator capability; workspace ownership does not grant it. To grant the local owner access, run this once from the repository root after user bootstrap, with the API stopped only if your environment requires exclusive database access. In a Linux or macOS shell, use `export` and `unset` as above:

```powershell
$env:PLATFORM_OPERATOR_EMAIL = 'owner@example.test'
uv run python -m scripts.provision_platform_operator
Remove-Item Env:PLATFORM_OPERATOR_EMAIL
```

Stop the API, workers, and Vite with `Ctrl+C`. Stop only the local dependencies with `docker compose --env-file .env -f infrastructure/docker/docker-compose.dev.yml down`; do not add `-v` unless you deliberately want to delete the local database and Redis data. For initial setup, authentication, workspace roles, health, metrics, and file-processing limits, see [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

### Development checks

Run linting and static type checking:

```powershell
uv run ruff check .
uv run ruff format --check backend tests scripts
uv run mypy backend scripts --explicit-package-bases
```

Run the frontend tests, production build, and API type check:

```powershell
npm --prefix apps/web test
npm --prefix apps/web run build
npm --prefix apps/web run check:api
```

Run the backend suite. It needs Docker, but no other setup:

```powershell
uv run python -m scripts.run_backend_tests
```

The command starts PostgreSQL and Redis for this run only, on free loopback ports, then migrates, checks for schema drift, runs pytest, and removes those services. It ignores an inherited or `.env` `DATABASE_URL`, and stops before migrating if the settings do not reach its own PostgreSQL server. Several runs can work at the same time, beside the development services. Extra arguments go to pytest. Without Docker, run the unit tests only:

```powershell
uv run python -m scripts.run_backend_tests --unit-only
```

[`docs/TESTING.md`](docs/TESTING.md#expected-skips) lists the tests that skip locally and the CI jobs that run them.

## Project Status

**Acceptance status:** M0–M12 remain in final acceptance before M13. The latest code-bearing baseline is PR #59 (`1c012f8`); PR #58 (`1977b9c`) was a documentation-only merge. The core worker/runtime baseline remains PR #37 (`3356557`), and the acceptance matrix records **9 PASS / 4 PARTIAL / 0 NOT VERIFIED** milestones. PRs #62 and #63 supply the M0 evidence. M2 was accepted at `772579e`. M3 was accepted at `9396219` (PR #71). M7 is implemented and waits for review and acceptance. M12 is implemented and waits for review; see [`docs/M12_EXIT_CRITERIA.md`](docs/M12_EXIT_CRITERIA.md). PR #44 covers all eight registered transformations, PR #47 adds owner TXT search, PR #49 verifies viewer search access/revocation denial, and PR #55 adds separate-workspace owner denial. PR #59 adds viewer access to the project-scoped reconstruction-session list and denial after membership revocation. PR #51 adds Prometheus export and PR #53 adds opt-in local reconciliation; production monitoring and scheduled cleanup remain unverified. M13 has not started and must not start until all original M0–M12 criteria pass with appropriate evidence.

PR #59 main run [51962366815](https://github.com/arifxlab/forgestruct/actions/runs/51962366815) passed all seven jobs, including authenticated reconstruction-session access checks. PR #58 docs-only main run [51960662472](https://github.com/arifxlab/forgestruct/actions/runs/51960662472) passed all seven jobs; PR #57 main run [51958640626](https://github.com/arifxlab/forgestruct/actions/runs/51958640626) passed all seven jobs with the non-deleting reconciliation smoke; PR #55 main run [51955104322](https://github.com/arifxlab/forgestruct/actions/runs/51955104322) verifies separate-owner search denial. Earlier runs verify PR #53 inventory/backup-guard tests, PR #51 exporter tests, PR #49 viewer search access/revocation, PR #47 owner TXT search, and PR #44 all eight transformations. The maintenance smoke does not launch the long-running daemon or establish production scheduling/alerting. See the [M0–M12 acceptance matrix](docs/M0_M12_ACCEPTANCE_MATRIX.md) for milestone verdicts and remaining criteria.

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
- Authenticated project-scoped TXT search coverage for owners and viewers, including 404 denial after membership revocation and for an unrelated workspace owner.
- Optional provider-independent Gemini AI analysis with structured evidence, authenticated APIs, and project-files UI.
- Linux parser/transformation process isolation and logical project/aggregate persistent-storage plus staging-reservation quotas.
- Scheduled local storage reconciliation with recorded findings and age-gated orphan cleanup, guarded by filesystem gates and the coordinated-backup quiescence check.
- Coordinated database/storage/staging backup sets with disposable restore verification in CI.
- S3-compatible backup-set publication/download verified against an isolated emulator; production bucket/KMS policy remains operator-managed.
- Dry-run-first retention pruning for verified backup sets with a configurable minimum keep count.

### Current verification

**Core runtime baseline:** PR #37 (`3356557b9ded82a36ea8381654aa44c2e4260291`); PR #55 adds a separate-workspace owner search-denial assertion, and PR #59 adds reconstruction-session read/denial coverage. PR #57 adds a non-deleting maintenance smoke; PR #44/#47/#49 provide transformation and owner/viewer search coverage. PR #51 adds Prometheus export; PR #53 adds the opt-in local reconciliation runner. PR #59 main run [51962366815](https://github.com/arifxlab/forgestruct/actions/runs/51962366815) passed all seven jobs, including the reconstruction-session access checks; PR #57 run [51958640626](https://github.com/arifxlab/forgestruct/actions/runs/51958640626) passed the maintenance smoke without launching the long-running daemon. PR #58 main run [51960662472](https://github.com/arifxlab/forgestruct/actions/runs/51960662472) passed all seven jobs as a documentation-only recheck. Production scheduling, scraping, alerting, external retention, physical-volume enforcement, and exhaustive tenant isolation remain unverified.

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
