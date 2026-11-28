# ForgeStruct

**Universal File Intelligence & Transformation Platform**

Understand anything. Organize everything. Transform intelligently.

ForgeStruct is a cross-platform platform designed to inspect, understand, organize, analyze, and transform digital files and projects through specialized intelligence engines.

It combines deterministic processing, format-specific adapters, optional AI capabilities, and verifiable transformation workflows.

## Vision

Turn complicated, unstructured, or poorly organized digital work into understandable, structured, maintainable, and useful outputs.

## Core Capabilities

- **Classification:** Identify file formats and content types.
- **Extraction:** Extract meaningful information from supported formats.
- **Analysis:** Understand document, code, data, and media structures.
- **Relationships:** Discover connections between files and components.
- **Planning:** Identify useful and safe transformation opportunities.
- **Transformation:** Produce structured and maintainable outputs.
- **Verification:** Validate generated results.
- **Reporting:** Explain findings, decisions, and changes.

## Applications

- Windows desktop application, initially.
- Browser-based web application.
- Shared intelligence and transformation backend.
- Local and cloud execution environments.

## Technology Stack

| Area | Technology |
|---|---|
| Desktop | Tauri 2 |
| Web | React + TypeScript |
| Backend | Python + FastAPI |
| Validation | Pydantic |
| Database | PostgreSQL |
| ORM | SQLAlchemy 2 |
| Migrations | Alembic |
| Job processing | Celery + Redis |
| Code parsing | Tree-sitter |
| Documents | PyMuPDF, python-docx, openpyxl |
| Data processing | Polars, Pandas |
| Testing | Pytest, Playwright |
| Infrastructure | Docker Compose |
| Python tooling | uv, Ruff, Mypy |

Technologies will be introduced incrementally as requirements justify them.

## Architecture

ForgeStruct initially follows a modular monolith architecture.

Its principal boundaries are:

- `apps/` — User-facing applications.
- `backend/` — API and application services.
- `engine/` — Core intelligence and transformation orchestration.
- `adapters/` — Format-specific integrations.
- `worker/` — Background execution.
- `packages/` — Shared contracts and reusable libraries.
- `infrastructure/` — Infrastructure and deployment configuration.
- `tests/` — Automated verification.
- `docs/` — Product and engineering documentation.

## Development Setup

### Prerequisites

- Python 3.12
- uv
- Git
- Docker Desktop
- Docker Compose

### Initialize

```powershell
git clone git@github.com:arifxlab/forgestruct.git
cd forgestruct

uv sync --locked
```

### Development checks

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy backend engine adapters worker packages
uv run pytest
```

These commands will become fully operational as implementation and test modules are introduced.

## Project Status

**Current milestone:** Sprint 0 — Engineering Foundation.

The project is under active development. Core application functionality has not yet been implemented.

## Engineering Principles

- Modular monolith before microservices.
- Explicit contracts between architectural boundaries.
- Adapter-driven format support.
- Local-first processing where practical.
- Optional AI rather than mandatory AI.
- Security and privacy by design.
- Human approval for consequential transformations.
- Deterministic verification wherever possible.
- Honest communication about unsupported formats and uncertainty.

## Documentation

Detailed product and engineering documentation is maintained in `docs/`.

## License

Proprietary. All rights reserved unless otherwise stated.
