
# ForgeStruct Architecture

**Version:** 0.4
**Last Updated:** 2026-12-03
**Architecture Style:** Modular Monolith
**Status:** Active Development

## 1. Purpose

ForgeStruct is a universal file intelligence and transformation platform.

Its architecture separates file acquisition, registration, storage, processing, extraction, persistence, and API delivery into maintainable application modules.

The system is designed to support multiple document formats and processing capabilities without coupling core workflows to a specific storage provider, extraction engine, or AI provider.

The current implementation prioritizes a reliable file lifecycle and a working PDF extraction pipeline.

## 2. Architectural Principles

### 2.1 Modular Monolith

ForgeStruct currently uses one deployable backend application organized into independent modules.

This approach provides:

- Clear separation of responsibilities.
- Straightforward local development.
- Shared transactional database access.
- Lower operational complexity than premature microservices.
- A future path toward independently deployable workers or services.

Modules should communicate through explicit service interfaces rather than importing implementation details unnecessarily.

### 2.2 Separation of Concerns

The application separates:

- HTTP request handling.
- Business orchestration.
- Domain and persistence models.
- Database access.
- File storage.
- Document extraction.
- Configuration and infrastructure.

API routes should translate HTTP requests into service calls and map domain exceptions into HTTP responses. They should not implement document extraction or storage mechanics.

### 2.3 Storage Abstraction

Application services depend on the storage protocol rather than directly manipulating provider-specific storage paths.

The current implementation provides local filesystem storage.

Storage operations include staging, registration-related object management, and copying stored objects into temporary processing locations.

### 2.4 Explicit Processing Boundaries

File registration and document extraction are separate operations.

A registered asset must be in the `AVAILABLE` state before PDF extraction can proceed.

Extraction reads a stored object without modifying the original file.

## 3. Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| API | FastAPI |
| Validation | Pydantic |
| ORM | SQLAlchemy 2.x |
| Migrations | Alembic |
| Database | PostgreSQL |
| Coordination and queues | Redis |
| PDF extraction | pypdf |
| Storage | Local filesystem |
| Dependency management | uv |
| Containerization | Docker Compose |
| Testing | pytest |
| Linting | Ruff |
| Static analysis | mypy |

## 4. High-Level Architecture

```text
                    Clients
                       |
                       v
                FastAPI Application
                       |
             +---------+----------+
             |                    |
             v                    v
        File APIs           PDF Extraction API
             |                    |
             v                    v
       File Services        PDF Processing Service
             |                    |
             v              +-----+------+
       Registration         |            |
             |              v            v
             v        Asset Extraction  Persistence
       Storage Layer        |            |
             |              v            v
             v         PDF Extraction  PostgreSQL
       Local Storage       Engine
             |
             v
       Original Files

       PostgreSQL <----> Redis
       (persistence)    (coordination)
```

This diagram represents the logical architecture, not a claim that every workflow currently runs asynchronously.

## 5. Application Structure

The backend follows a responsibility-oriented structure.

```text
backend/
└── app/
    ├── api/
    │   └── pdf_extraction.py
    ├── core/
    │   └── configuration and shared application concerns
    ├── db/
    │   └── database configuration and session management
    ├── models/
    │   ├── file_asset.py
    │   └── pdf_extraction.py
    ├── services/
    │   ├── file_format_detection.py
    │   ├── pdf_extraction.py
    │   ├── pdf_asset_extraction.py
    │   ├── pdf_extraction_persistence.py
    │   └── pdf_processing.py
    ├── storage/
    │   ├── protocols.py
    │   ├── local.py
    │   └── factory.py
    └── main.py
```

The tree highlights important current modules. It is not an exhaustive listing of every source file.

### API Layer

Responsible for:

- HTTP routing.
- Request parameter validation.
- Response serialization.
- HTTP status codes.
- Translating service exceptions into HTTP errors.

### Service Layer

Responsible for:

- File lifecycle operations.
- Format detection.
- PDF extraction orchestration.
- Asset state validation.
- Persistence workflows.

### Model Layer

Responsible for representing persistent entities and their relationships.

SQLAlchemy models define database structure and relationships. Alembic manages schema evolution.

### Storage Layer

Responsible for stored-object operations behind a storage protocol.

The local backend handles filesystem-specific behavior, including safe object access and copy operations.

## 6. File Lifecycle

The file lifecycle separates incoming file handling from processing.

```text
Incoming File
     |
     v
Staging
     |
     v
Registration
     |
     v
FileAsset
     |
     v
AVAILABLE
     |
     v
Format Detection
     |
     v
Processing Workflow
```

A file asset records its ownership, original filename, declared media type, size, checksum, storage backend, storage key, and lifecycle status.

The `AVAILABLE` status indicates that registration has completed and the asset is eligible for downstream processing.

The asset's storage backend is recorded on the asset itself. Processing resolves the backend using this recorded value rather than assuming every asset uses the currently configured default backend.

## 7. Storage Architecture

### 7.1 Storage Protocol

Application services interact with the storage abstraction.

The protocol allows the application to work with storage implementations without embedding local filesystem assumptions into processing services.

### 7.2 Local Filesystem Backend

The current backend stores objects on the local filesystem.

Its responsibilities include:

- Resolving storage keys.
- Validating object access.
- Safely writing stored objects.
- Reading or copying stored objects.
- Preventing unintended overwrites.
- Cleaning up temporary resources.

### 7.3 Temporary Processing Copies

PDF extraction does not operate directly on the original stored object.

The asset extraction service:

1. Loads the asset and validates its status.
2. Resolves its storage backend.
3. Copies the object to a temporary local directory.
4. Runs PDF extraction against the temporary copy.
5. Removes the temporary directory when processing exits.

This keeps extraction independent of the storage provider's physical representation and protects the original stored object from accidental modification.

## 8. PDF Processing Architecture

PDF processing is separated into three main responsibilities.

### 8.1 PDF Extraction Engine

Module:

`backend/app/services/pdf_extraction.py`

Responsibilities:

- Validate PDF input.
- Reject unsupported or invalid input.
- Read PDF metadata.
- Determine page count.
- Extract text page by page.
- Return normalized extraction results.

The extraction engine uses pypdf.

Synchronous PDF parsing is executed through `asyncio.to_thread` to avoid directly blocking the asynchronous request handler during parsing.

### 8.2 Asset Extraction Service

Module:

`backend/app/services/pdf_asset_extraction.py`

Responsibilities:

- Retrieve a registered file asset.
- Validate asset availability.
- Resolve the correct storage backend.
- Create a temporary processing copy.
- Invoke the PDF extraction engine.
- Clean up temporary resources.

This service does not persist extraction results.

It owns a short database transaction for loading the asset and reading the storage information. Storage copying and PDF parsing occur after that transaction ends.

### 8.3 Extraction Persistence Service

Module:

`backend/app/services/pdf_extraction_persistence.py`

Responsibilities:

- Retrieve and lock the target file asset.
- Verify that the asset still exists and is available.
- Prevent duplicate extraction records.
- Persist PDF metadata.
- Persist individual page text.
- Commit the extraction as one database transaction.

The asset row is locked during the persistence transaction to serialize concurrent attempts for the same asset.

A unique database constraint on `pdf_extractions.file_asset_id` provides an additional integrity safeguard.

### 8.4 Processing Orchestrator

Module:

`backend/app/services/pdf_processing.py`

The orchestrator coordinates the extraction and persistence services.

```text
File Asset ID
     |
     v
PDF Asset Extraction
     |
     v
Normalized PDF Result
     |
     v
PDF Extraction Persistence
     |
     v
Persisted Extraction
```

The orchestrator does not duplicate extraction or persistence logic.

## 9. PDF Persistence Model

PDF extraction data is stored separately from the original file asset.

### 9.1 PdfExtraction

One extraction record belongs to one file asset.

It stores:

- File asset ID.
- PDF title.
- Author.
- Subject.
- Creator.
- Producer.
- Page count.
- Creation and update timestamps.

The file asset ID has a unique constraint, enforcing one persisted extraction per asset in the current implementation.

### 9.2 PdfExtractionPage

Each extracted page is stored as an individual record.

It stores:

- Extraction ID.
- Page number.
- Extracted text.

The database enforces:

- A positive page number.
- Unique page numbers within one extraction.
- A non-null text value.
- A foreign key to the parent extraction.

An empty page text value is valid because a PDF page may contain no extractable text.

### 9.3 Referential Integrity

Deleting a file asset cascades to its extraction record. Deleting an extraction cascades to its page records.

This prevents orphaned extraction data.

## 10. Database and Transaction Boundaries

Database transactions are kept focused around database work.

Current service conventions:

| Operation | Transaction responsibility |
|---|---|
| File registration | Registration service |
| Asset lookup for extraction | Asset extraction service |
| Extraction persistence | Persistence service |

The asset extraction service reads the asset and storage information inside a short transaction, then performs filesystem and parsing operations outside that transaction.

The persistence service owns its transaction and locks the target asset while checking and creating extraction data.

Callers must provide an `AsyncSession` without an already active transaction when invoking services that own their transaction.

This convention avoids holding database transactions open during potentially expensive file I/O and parsing.

## 11. API Architecture

Current PDF extraction endpoint:

```http
POST /files/{file_asset_id}/pdf-extraction
```

The endpoint:

1. Validates the UUID path parameter.
2. Obtains an asynchronous database session.
3. Calls the PDF processing orchestrator.
4. Maps domain exceptions to HTTP responses.
5. Returns the persisted extraction and page data.

Important response mappings:

| Condition | HTTP status |
|---|---:|
| Extraction created | 201 |
| File asset not found | 404 |
| Asset unavailable | 409 |
| Extraction already exists | 409 |
| Unsupported document format | 415 |
| Invalid or encrypted PDF | 422 |

The endpoint currently performs processing synchronously within the request workflow. Background PDF processing is planned for a later milestone.

## 12. Redis and Asynchronous Work

Redis is part of the infrastructure stack and supports coordination and worker-related workflows.

The existing file-processing foundation includes durable worker claim, lease, retry, and fencing mechanisms.

However, the current PDF endpoint does not enqueue a PDF extraction job. It invokes the processing orchestrator directly.

Future asynchronous processing should reuse the established worker foundation rather than introducing a separate, inconsistent job lifecycle.

## 13. Error Handling

Errors are handled at the layer where they can be interpreted correctly.

Examples:

- Storage errors originate from the storage implementation.
- PDF parsing errors originate from the extraction engine.
- Missing or unavailable assets are reported by asset-level services.
- Duplicate extraction attempts are rejected by persistence.
- The API translates expected service exceptions into HTTP responses.

Unexpected exceptions should not be silently converted into successful responses.

## 14. Security and Reliability Considerations

Current architectural safeguards include:

- Content-based file format detection.
- Validation of asset availability before extraction.
- Storage access through an abstraction.
- Safe local object-copy behavior.
- Temporary processing copies.
- Atomic persistence of extraction metadata and page records.
- Database foreign keys and uniqueness constraints.
- Asset row locking during extraction persistence.
- Cleanup of temporary processing resources.

Further hardening remains necessary for production deployment, including authentication, authorization, quotas, retention policies, malware scanning, and resource limits.

## 15. Current Limitations

The architecture does not yet provide:

- OCR for scanned PDFs.
- Image or table extraction.
- PDF extraction versioning.
- Automatic reprocessing.
- Background PDF extraction jobs.
- Multiple production storage providers.
- AI enrichment or embeddings.
- Semantic search or retrieval.
- Production authentication and authorization.

These capabilities belong to future milestones and should not be treated as existing functionality.

## 16. Architectural Evolution

Future development should preserve the modular boundaries established here.

Planned areas include:

1. Additional document extraction engines.
2. Transformation pipelines.
3. Asynchronous processing through durable workers.
4. AI enrichment and structured analysis.
5. Search and retrieval.
6. Stronger security and production operations.

New capabilities should extend existing abstractions where appropriate instead of duplicating file lifecycle, storage, and processing logic.

## 17. Architecture Decision Rule

Prefer the simplest design that preserves:

- Correctness.
- Clear ownership of responsibilities.
- Data integrity.
- Safe resource handling.
- Testability.
- A practical path to future extension.

Do not introduce distributed services, abstractions, or infrastructure solely for hypothetical scale.

ForgeStruct should evolve from working, verified capabilities.
