# ForgeStruct Architecture

**Version:** 0.8
**Last Updated:** 2026-12-17
**Architecture Style:** Modular Monolith
**Project Status:** Active Development

---

## 1. Purpose

ForgeStruct is a modular file intelligence and transformation platform designed to provide reliable file acquisition, registration, storage, processing, extraction, and structured data delivery.

The architecture separates the responsibilities of:

- File upload and staging
- Durable file registration
- Permanent file storage
- File format detection
- Document processing and extraction
- Extraction persistence
- API delivery

The system is designed around explicit lifecycle boundaries, durable processing operations, storage abstraction, and controlled database transactions.

The current implementation includes durable file registration; PDF, DOCX, XLSX, CSV, and plain-text extraction pipelines; a registry-backed transformation engine for XLSX → CSV, CSV → JSON, JSON → CSV, CSV → XLSX, JSON → XLSX, XLSX → JSON, JSON → HTML, and CSV → HTML; and optional, durable AI analysis. Registration and processing use separate worker processes and operation lifecycles.

## 2. Architectural Principles

### 2.1 Modular Monolith

ForgeStruct uses a modular monolith architecture.

Application responsibilities are separated into modules within one Python application rather than distributed across independent services.

This approach keeps development and deployment manageable while maintaining clear boundaries between responsibilities.

### 2.2 Separation of Responsibilities

The system separates:

- API request handling
- File staging
- Registration admission
- Registration execution
- Permanent storage
- File format detection
- Document extraction
- Extraction persistence

API endpoints coordinate application services but do not directly implement the underlying processing workflows.

### 2.3 Storage Abstraction

Application services depend on storage protocols rather than directly depending on a particular storage implementation.

This allows storage implementations to evolve without requiring changes throughout the application.

### 2.4 Durable Registration

File registration is represented by a persistent operation rather than an in-memory background task.

Registration operations support durable claims, leases, retries, and fenced state transitions.

The API process and registration worker are separate execution processes.

### 2.5 Explicit Processing Boundaries

A file asset must be registered and have an `AVAILABLE` status before document extraction can proceed.

Extraction operates on the stored original through a temporary processing copy. It does not modify the original asset.

### 2.6 Controlled Transactions

Database transactions are kept separate from potentially long-running storage and document-processing operations where practical.

Services that own transactions define their transaction boundaries explicitly.

## 3. Technology Stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| API framework | FastAPI |
| Data validation | Pydantic |
| ORM | SQLAlchemy 2.x |
| Database migrations | Alembic |
| Relational database | PostgreSQL |
| Coordination infrastructure | Redis |
| PDF extraction | pypdf |
| DOCX extraction | python-docx |
| XLSX extraction | openpyxl (read-only metadata access plus bounded OOXML streaming) |
| Permanent storage | Local filesystem |
| Staging storage | Durable local staging |
| Dependency management | uv |
| Infrastructure | Docker Compose |
| Testing | pytest |
| Linting | Ruff |
| Type checking | mypy |

## 4. High-Level Architecture

ForgeStruct has API request handling, background file registration, and durable background processing for extraction, transformations, and optional AI analysis.

```text
                         Clients
                            |
                            v
                       FastAPI API
               /            |             \
              v             v              v
        Health API    File Registration  Extraction and Transformation
                           API               APIs
                            |                 |
                            v                 v
                    Registration and Processing Admission
                            |                 |
                            v                 v
                    PostgreSQL Operations and File Assets
                       /                    \
                      v                      v
             Registration Worker      Processing Worker
                      |                      |
                      v                      v
              Permanent Storage       Format-Specific Extraction or
                                      Registry-Backed Transformation
                                               |
                                               v
                                    Extraction Results / Published Outputs
                                               |
                                               v
                                          PostgreSQL


                    Infrastructure
                     /          \
                    v            v
               PostgreSQL      Redis
               (persistence)  (coordination)
```

The diagram represents logical responsibilities and interactions. It does not represent every internal service call or transaction.

The registration and processing workers are separate processes. Starting the FastAPI application does not automatically start either worker.

Both worker types register `starting`, `ready`, `stopping`, and `stopped` lifecycle states in the PostgreSQL `worker_processes` table and refresh a database-clock heartbeat. This registry is operational diagnostics only: operation ownership remains in each durable operation row, protected by its lease expiration and fencing generation. Redis does not own worker readiness, operation status, retries, or recovery.

## 5. Application Structure

The application is organized around API, staging, worker, service, storage, database, and domain responsibilities.

```text
backend/app/
├── api/
│   ├── file_registration.py
│   ├── docx_extraction.py
│   ├── xlsx_extraction.py
│   ├── health.py
│   └── pdf_extraction.py
│
├── core/
│   ├── config.py
│   └── logging.py
│
├── db/
│   └── session.py
│
├── models/
│   ├── file_asset.py
│   ├── docx_extraction.py
│   ├── file_registration_operation.py
│   ├── pdf_extraction.py
│   └── ...
│
├── staging/
│   ├── exceptions.py
│   ├── factory.py
│   ├── local.py
│   ├── locking.py
│   ├── protocols.py
│   └── types.py
│
├── storage/
│   ├── factory.py
│   ├── local.py
│   ├── protocols.py
│   └── types.py
│
├── services/
│   ├── file_format_detection.py
│   ├── file_signatures.py
│   ├── docx_asset_extraction.py
│   ├── docx_extraction.py
│   ├── xlsx_asset_extraction.py
│   ├── xlsx_extraction.py
│   ├── file_registration.py
│   ├── file_registration_admission.py
│   ├── file_registration_claim.py
│   ├── file_registration_completion.py
│   ├── file_registration_failure.py
│   ├── file_registration_lease.py
│   ├── file_registration_worker.py
│   ├── file_classification.py
│   ├── ingestion_batches.py
│   ├── registration_inspection.py
│   ├── registration_recovery.py
│   ├── registration_storage_cleanup.py
│   ├── storage_findings.py
│   ├── pdf_asset_extraction.py
│   ├── pdf_extraction.py
│   ├── pdf_extraction_persistence.py
│   ├── pdf_processing.py
│   ├── processing_operation_admission.py
│   ├── processing_operation_completion.py
│   ├── processing_operation_executor.py
│   ├── registration_claim.py
│   └── registration_fingerprint.py
│
├── workers/
│   └── registration.py
│
└── main.py
```

The structure is representative rather than exhaustive. Supporting modules, schemas, repositories, and domain models are omitted from this overview.

### 5.1 API Layer

The API layer exposes HTTP endpoints and translates application outcomes into HTTP responses.

It is responsible for:

- Request validation
- Dependency injection
- Calling application services
- Response serialization
- HTTP error mapping

### 5.2 Staging Layer

The staging layer provides durable temporary storage for incoming uploads.

It exposes a protocol and a configured implementation, allowing the registration workflow to operate without directly depending on local staging internals.

### 5.3 Worker Layer

The worker entry point provides an independent process for executing durable file-registration operations.

The worker service contains the operation-processing orchestration, while smaller services handle claiming, lease renewal, completion, and failure transitions.

### 5.4 Service Layer

The service layer contains application workflows and business operations.

Services coordinate storage, staging, database operations, format detection, and document processing without placing those responsibilities inside HTTP endpoints.

## 6. File Acquisition and Registration Lifecycle

File acquisition and registration are separate from document extraction.

The registration workflow is:

```text
Incoming Upload
      |
      v
Durable Staging
      |
      v
Registration Admission
      |
      v
Registration Operation
      |
      v
Worker Claim
      |
      v
Staging Verification
      |
      v
Permanent Storage Publication
      |
      v
Storage Verification
      |
      v
Registration Completion
      |
      v
FileAsset AVAILABLE
```

### 6.1 Upload and Staging

The file-registration API accepts multipart uploads through:

`POST /projects/{project_id}/files`

The upload is streamed into the configured staging backend in bounded chunks.

Staging records the file content and its metadata, including:

- Staging key
- File size
- SHA-256 checksum

The configured maximum upload size is enforced during staging.

If an upload cannot be admitted as a registration operation, the API attempts best-effort cleanup of the staged object.

### 6.2 Registration Admission

After staging, the admission service validates the registration request and creates or retrieves a durable registration operation.

Admission includes:

- Project validation
- Optional ingestion batch validation
- Idempotency key validation
- Staged-object metadata validation
- Registration operation persistence

An idempotency replay returns the existing operation. The original staged object belonging to that operation must remain untouched.

Admission is the only place that enforces the storage quotas. An accepted registration holds its reservation until it is completed, discarded, or purged, so it can finish after a quota was lowered or while another object's size is unknown. Publication still verifies the object's identity, size, and hash.

Before publication the worker scans the verified content for malware and identifies its real format. Infected content becomes `quarantined` and never gets a file asset. See [`SECURITY.md`](SECURITY.md#66-upload-security--current-implementation).

### 6.3 Durable Registration Operations

A registration operation represents the durable work required to publish a staged file into permanent storage and create its file asset.

The operation records information needed to process and recover the work, including its status, staging reference, file metadata, storage destination, attempt count, and lease information.

The operation is not dependent on the lifetime of the HTTP request.

### 6.4 Worker Execution

The registration worker claims eligible operations and processes at most one operation per `run_once()` invocation.

Its responsibilities include:

1. Claiming an eligible registration operation.
2. Maintaining the claim through lease renewal.
3. Inspecting existing permanent storage content.
4. Verifying staged-object metadata.
5. Publishing staged content when necessary.
6. Inspecting and verifying published content.
7. Completing registration through a database transaction.
8. Recording classified failures through fenced state transitions.

Storage verification checks the storage key, file size, and SHA-256 checksum against the registration metadata.

Existing matching storage content can be recognized and reused during recovery rather than blindly publishing it again.

### 6.5 Lease and Retry Handling

The worker uses durable leases to coordinate operation ownership.

Lease renewal runs while an operation is being processed. If lease renewal becomes uncertain or ownership is lost, processing avoids completing the operation under an invalid claim.

Failures are classified into dispositions that determine whether an operation should be retried or moved to a terminal state.

Retry scheduling uses configurable parameters:

- Maximum attempts
- Initial retry delay
- Backoff multiplier
- Maximum retry delay
- Jitter ratio

Fenced transitions prevent stale workers from completing or failing operations after losing ownership.

Claims are selected and acquired transactionally with row locking and `SKIP LOCKED`. When an expired processing lease is reclaimed, the claim transaction increments the fencing generation before assigning the new owner. An expired operation at its configured attempt limit moves to `needs_attention` rather than being claimed again. Recovery preserves storage objects and write intents; it never treats lease expiry as permission to delete or overwrite a possibly valid output.

### 6.6 Registration Completion

After permanent storage content has been verified, the completion service persists the resulting file asset and transitions the registration operation.

The resulting file asset becomes available for subsequent processing.

## 7. Staging and Permanent Storage

ForgeStruct distinguishes between staging storage and permanent storage.

### 7.1 Staging Storage

Staging holds uploaded content while it awaits registration processing.

Its responsibilities include:

- Receiving upload streams
- Enforcing upload size limits
- Calculating content metadata
- Persisting staged objects
- Inspecting staged objects
- Providing access to ready staged content
- Deleting unused staged objects

The staging protocol isolates the registration workflow from the concrete staging implementation.

### 7.2 Permanent Storage

Permanent storage holds registered file content.

The storage abstraction exposes the operations required by application services, including storing and inspecting objects.

The local filesystem is the current implementation.

Each file asset records the storage information needed to resolve its original content later.

### 7.3 Processing Copies

Document extraction does not operate by modifying the permanent original.

The extraction service obtains a temporary local copy of the stored object. PDF parser admission transfers cleanup to its process-wide execution registry; DOCX, XLSX, CSV, and plain-text parser admission transfer cleanup to their bounded parser-thread completion callback, including when the async caller is cancelled or times out.

This separates document processing from permanent storage implementation details.

### 7.4 Original File-Content Retrieval

`GET /files/{file_asset_id}/content` uses the asset's recorded storage backend and is guarded by the shared file-reader authorization dependency. It serves only available assets, inspects actual size/SHA-256 under the storage object's existing gate before allocating a temporary path, then copies and verifies the response bytes again before returning an attachment. The response is `application/octet-stream`, `private, no-store`, and `nosniff`; the temporary copy is removed when the response ends, also after an error or a disconnect. The database session is closed before the copy is made, so a slow client holds no connection. Deleted/tombstoned assets are not retrievable, and the original object is never modified.

## 8. PDF Processing Architecture

PDF processing is divided into three primary responsibilities.

### 8.1 PDF Extraction Engine

`pdf_extraction.py` contains the PDF extraction logic.

Responsibilities include:

- Validating PDF input
- Extracting document metadata
- Determining page count
- Extracting text page by page

The current implementation uses `pypdf`.

PDF parser executions run in a bounded process-wide `ThreadPoolExecutor`, independently of caller event loops. A bounded admission registry tracks running and queued executions and transfers temporary-input ownership when work is admitted.

### 8.2 PDF Asset Extraction Service

`pdf_asset_extraction.py` coordinates extraction from a registered file asset.

Its responsibilities include:

1. Retrieving the file asset.
2. Validating that the asset exists and is available.
3. Resolving the asset's recorded storage backend.
4. Creating a temporary processing copy.
5. Invoking the PDF extraction engine.
6. Transferring temporary-directory ownership at parser admission and cleaning it after execution/reaping.

The service does not persist extraction results.

The asset database read is performed in a short transaction. Storage I/O and PDF parsing happen after that transaction has ended. If the caller is cancelled after parser admission, the execution registry retains the temporary directory until the worker and any surviving child no longer need it.

### 8.3 DOCX Extraction Engine and Asset Service

`docx_extraction.py` validates DOCX package parts and configured archive limits, then uses `python-docx` to extract core properties and ordered body paragraphs, headings, and table cell text. A bounded two-thread executor keeps synchronous parsing away from the async worker event loop so lease renewal can continue. Input size, archive members and expanded bytes, output bytes, block count, table-cell count, and elapsed wait time are bounded. Cancellation or timeout does not delete a copy while its parser thread is still using it.

`docx_asset_extraction.py` reads an available asset and its recorded storage backend in a short transaction, copies the original into a private temporary directory, invokes the parser, and leaves the permanent original unchanged. DOCX parsing does not provide hard OS-level memory or CPU isolation; a timed-out Python thread cannot be forcibly terminated.

### 8.4 PDF Processing Orchestrator

`pdf_processing.py` coordinates the extraction and persistence services.

It connects the extraction result to the persistence workflow without merging the responsibilities of those services.

### 8.5 PDF Extraction Persistence

`pdf_extraction_persistence.py` persists extraction metadata and page-level text.

Its responsibilities include:

- Retrieving and locking the target file asset
- Ensuring the asset exists and is available
- Preventing duplicate extraction records
- Persisting extraction metadata
- Persisting page-level text
- Committing the persistence transaction

The asset row is locked during the persistence workflow. Database constraints provide additional protection against duplicate extraction records.

### 8.6 Plain-Text Extraction Engine and Asset Service

`txt_extraction.py` strictly decodes UTF-8 or BOM-marked UTF-16, rejects binary/control content, and returns encoding, character/line counts, and ordered lines. A process-wide two-slot thread pool uses non-blocking admission; temporary input ownership remains with the parser thread until it exits, even after timeout or cancellation. The asset service checks the registered asset and configured input limit in a short transaction, copies through the asset's recorded storage backend, and verifies the copy against the registered size and SHA-256 before parsing.

The parser bounds input bytes (20 MiB by default), UTF-8 output bytes (20 MiB), lines (100,000), and async wall-time wait (60 seconds). These application limits and bounded threads do not provide hard OS memory/CPU isolation; timeout cannot forcibly stop a running thread.

## 9. Extraction Persistence Models

PDF, DOCX, XLSX, CSV, and TXT extraction persistence are represented through format-specific relational models.

The current model supports:

- One extraction record per file asset
- Multiple page records per extraction
- Structured extraction metadata
- Page-level extracted text
- Ordered DOCX paragraphs, headings, and table-cell data
- XLSX workbook properties, ordered worksheet metadata, and typed non-empty/formula cells
- CSV rows and ordered plain-text lines
- Referential integrity between assets, extractions, and pages

Database constraints and cascading relationships maintain consistency between related records.

Each shared-worker extraction result also records the source asset ID, its SHA-256 at completion, the processing-operation ID, an extractor version, and creation time. Legacy results remain readable and are marked `legacy` when no version was previously captured. Format-specific content remains normalized into pages, blocks, worksheets/cells, CSV rows, or text lines.

### 9.1 DOCX Persistence Model

DOCX results are stored in one `docx_extractions` row per file asset, with core properties and child `docx_extraction_blocks` ordered by sequence number. Blocks preserve paragraph/heading style and table rows/cells as structured JSON. Unique, check, and foreign-key constraints protect the result shape and cascading relationships.

### 9.2 XLSX Persistence Model

XLSX results use one `xlsx_extractions` row per asset, ordered `xlsx_extraction_worksheets` rows, and normalized `xlsx_extraction_cells` rows. Worksheet order, visibility, and observed physical-cell bounds are explicit; cell coordinates are unique per worksheet. Values use a type discriminator and JSON scalar representation; numeric values retain their decimal XML representation as strings tagged `number`, dates/times use ISO representations, and formulas retain text plus optional workbook-stored cached values. Formula text is never evaluated. Cell rows are inserted in bounded batches as part of the same fenced completion transaction.

Plain-text results use one `txt_extractions` row per asset and ordered `txt_extraction_lines` rows. The extractor accepts UTF-8 and BOM-marked UTF-16 only; input bytes, persisted UTF-8 output bytes, line count, and wall time are bounded. Other formats retain their own metadata and structure instead of being forced into line records.

### 9.3 Extraction Contract and Provenance

Extraction API responses share `file_asset_id`, `processing_operation_id`, `source_sha256`, `extractor_version`, and `created_at`. The durable operation is the source of processing state and safe error codes; successful-result endpoints are available only after result persistence. Version identifiers describe the adapter contract, not the version of the input document or every upstream parsing dependency.

PDF, DOCX, XLSX, CSV, and TXT results retain their format-specific representation: pages, document blocks/tables, worksheets/cells, delimited rows, and text lines respectively. Large tabular and line results use bounded keyset pagination.

## 10. Database Transaction Boundaries

Database transactions are kept explicit across the registration and extraction workflows.

### 10.1 Registration Admission

Registration admission persists the durable operation and its associated metadata.

The API does not perform permanent storage publication as part of the admission transaction.

### 10.2 Registration Execution

The worker uses separate database sessions for claiming, lease renewal, completion, and failure transitions.

Storage publication and content verification occur outside the database transaction used to claim or complete the operation.

### 10.3 PDF Asset Extraction

The extraction service retrieves the asset in a short database transaction.

Temporary file creation, storage access, and PDF parsing happen outside that transaction.

### 10.4 PDF Extraction Persistence

The persistence service owns the transaction used to lock the asset and persist extraction records and page data.

### 10.5 DOCX Processing Completion

The shared processing completion service verifies operation type and lease generation, locks and revalidates the asset, and persists the DOCX result and completed operation in one transaction. A lost lease or persistence conflict rolls back both result rows and the operation status update.

### 10.6 XLSX Processing Completion

The same completion service applies operation identity/type, processing status, lease owner, lease generation, and unexpired-lease fencing before persisting XLSX metadata, worksheets, cell batches, and the completed operation transactionally. A failed or stale completion rolls back every XLSX result row.

Services that own their transaction boundaries expect callers to provide an `AsyncSession` without an already-active transaction.

This avoids accidental nested transaction ownership and makes commit and rollback behavior explicit.

## 11. API Architecture

The API exposes file registration, registration status, file asset retrieval, health checks, PDF/DOCX/XLSX/CSV/TXT extraction, project-scoped transformation capability discovery, and transformation execution, status, and output retrieval.

### 11.1 File Registration

`POST /projects/{project_id}/files`

Accepts a multipart upload and an `Idempotency-Key` header. Optional form fields are `ingestion_batch_id` and, for files of a batch, `relative_path`.

The endpoint stages the upload and admits a durable registration operation.

It returns **202 Accepted**, indicating that registration has been accepted for asynchronous execution.

### 11.2 Registration Status

`GET /projects/{project_id}/file-registrations/{operation_id}`

Retrieves the registration operation associated with the specified project.

The response includes operation status, file metadata, the identified format, the scan result, attempt count, error information where available, and timestamps.

`GET /projects/{project_id}/file-registrations` lists registrations by status and batch. `POST .../{operation_id}/retry` and `/discard` recover or give up a stopped one, and `GET .../{operation_id}/events` returns the recorded decisions. Platform operators use the same actions under `/platform/file-registrations`.

`/projects/{project_id}/ingestion-batches` creates, lists, completes, and cancels batches. A batch is not a transaction: each file has its own registration and outcome, and the batch's counts are calculated from them.

### 11.3 File Asset Retrieval

`GET /files/{file_asset_id}`

Retrieves the registered file asset and its public metadata.

The response does not expose internal storage keys or storage backend details.

### 11.4 PDF Extraction Creation

`POST /files/{file_asset_id}/pdf-extraction`

Starts PDF extraction for an available registered file asset.

The endpoint admits a durable PDF-processing operation in PostgreSQL and returns `202 Accepted`; a separate processing worker claims and executes the operation.

### 11.5 DOCX Extraction Creation and Retrieval

`POST /files/{file_asset_id}/docx-extraction` admits a durable `docx_extraction` operation and returns `202 Accepted`. `GET /files/{file_asset_id}/docx-extraction` returns persisted core properties and ordered structural blocks. Both endpoints use the existing file-asset writer/reader authorization dependencies; clients can poll the shared processing-operation status endpoint.

### 11.6 XLSX Extraction Creation and Retrieval

`POST /files/{file_asset_id}/xlsx-extraction` admits a durable `xlsx_extraction` operation and returns `202 Accepted`. `GET /files/{file_asset_id}/xlsx-extraction` returns workbook properties and worksheet metadata, not cell arrays. `GET /files/{file_asset_id}/xlsx-extraction/worksheets/{worksheet_id}/cells` returns a bounded keyset page ordered by row and column. The route scopes worksheet lookup through the requested asset's extraction and uses existing writer/reader authorization; cross-asset worksheet IDs return 404. Clients poll the shared processing-operation endpoint.

### 11.7 PDF Extraction Retrieval

The PDF extraction retrieval endpoint exposes persisted extraction metadata and page-level results.

This allows clients to retrieve previously generated extraction results without repeating the extraction process.

### 11.8 HTTP Error Mapping

The API maps application outcomes to appropriate HTTP responses.

The file-registration API includes mappings for:

- `404 Not Found` — missing project, ingestion batch, registration operation, or file asset.
- `409 Conflict` — archived or non-writable resources, idempotency conflicts, and conflicting registration state.
- `413 Content Too Large` — upload exceeds the configured size limit.
- `422 Unprocessable Content` — invalid registration metadata or request values.
- `202 Accepted` — registration operation successfully admitted.

The PDF, DOCX, and XLSX APIs additionally distinguish missing assets, unavailable or conflicting asset states, unsupported formats, and invalid extraction requests. XLSX parser failures use stable `XLSX_*` operation error codes without exposing parser diagnostics or workbook data.

### 11.9 API Versioning

**Decision (M1):** the API does not use a version prefix in its URLs. This is the current contract, not a missing feature.

- The backend serves resource paths at its root, such as `/health/live`, `/auth/login`, and `/projects/{project_id}/files`.
- `/api` belongs to the deployment. Nginx and the Vite development server remove it before a request reaches the backend, so it is not a version.
- `info.version` in `/openapi.json` describes the release. Clients cannot use it to select behavior.
- The generated frontend types are the compatibility check. CI fails when they differ from the backend's OpenAPI document.
- The validation broker's `/internal/v1` paths are a separate private interface.

**Reasons:** no M1 requirement asks for a prefix, and [`ENGINEERING_STANDARDS.md`](ENGINEERING_STANDARDS.md#5-api-standards) asks for versioning only when compatibility requirements justify it. The known consumers are the web client, the container health checks, and the setup check, which are all in this repository and change together with the API. Moving the paths to `/api/v1` now would break them without helping any client. `backend/app/api/v1/` is an empty package from the initial project layout and serves no routes.

**Future decision:** decide on URL-prefix versioning before either of these happens:

1. A client that is released separately from this repository starts to depend on the API.
2. An incompatible change must be available beside the old behavior.

A compatible introduction would serve the same routers under the new prefix and keep the current paths until their clients have moved.

`tests/unit/test_openapi_contract.py` fails if a served path gains an `/api` or version prefix, so this contract cannot change by accident.

## 12. Redis and Asynchronous Work

Redis is part of the infrastructure stack and supports coordination and worker-related workflows.

The file-registration workflow is backed by persistent registration operations in PostgreSQL. Its correctness does not depend solely on an in-memory task or an HTTP request remaining alive.

### 12.1 Registration Worker Process

The registration worker is launched independently:

```powershell
uv run python -m backend.app.workers.registration
```

The API process is started separately:

```powershell
uv run uvicorn backend.app.main:app --reload
```

The worker:

- Creates a unique worker identifier.
- Continuously polls for eligible registration operations.
- Processes one claimed operation per iteration.
- Waits between iterations when no work is available.
- Handles SIGINT and SIGTERM shutdown signals.
- Disposes its database engine when stopping.
- Logs operation outcomes and iteration failures.

The worker runner catches iteration-level exceptions and continues its polling loop.

The application does not currently provide deployment-level worker supervision or automatic process restart guarantees. Those responsibilities belong to the deployment and operational environment.

### 12.2 Processing Worker Execution

PDF, DOCX, and XLSX extraction, file transformations, and AI analysis are admitted through authorized API routes as durable processing operations and executed by the same separate processing worker, not synchronously in the request and not by the registration worker. PostgreSQL stores operation state, retry scheduling, and lease ownership; generation-based fencing protects atomic result persistence and operation completion. Lease renewal is operation-type generic and retains the same owner/generation/expiry predicates. PDF parsing runs in a spawned child process; DOCX and XLSX use separate bounded two-slot thread pools. XLSX revalidates package content types and relationships, streams worksheet XML without trusting dimensions, and applies archive, shared-string, worksheet, cell, cell-content, output, coordinate, XML-depth, and wall-time limits. Its use of `openpyxl` in read-only mode does not provide hard memory/CPU isolation; shared strings and workbook-level structures still consume memory, and timed-out threads cannot be forcibly stopped. Per-process parser limits multiply with worker replicas.

### 12.3 Project Search and Retrieval

Project search reads persisted PDF pages, DOCX blocks, XLSX cells, CSV rows, and TXT lines directly; the extraction tables remain authoritative and there is no separate search document, queue, or search worker. PostgreSQL expression GIN indexes apply `to_tsvector('simple', ...)` to each extracted-content expression and to registered filenames, and PostgreSQL updates those indexes transactionally with extraction and file rows. A failed extraction operation is excluded when its operation record is present; completed extraction data and legacy records without operation links remain searchable only for files whose status is `available`.

`POST /projects/{project_id}/search` requires the existing project-reader authorization dependency. The SQL query includes the requested project ID, available-file status, optional format, and successful-operation condition before returning rows. It uses `websearch_to_tsquery`, `ts_rank_cd`, `ts_headline`, deterministic score/file/format/source ordering, a 1–50 page size, and a maximum offset of 5,000. The response includes a bounded snippet, source location, relevance score, extractor version, and extraction timestamp; it never includes storage keys or full document records. See [`M9_SEARCH_AND_RETRIEVAL.md`](M9_SEARCH_AND_RETRIEVAL.md) for the contract and recovery details.

## 13. Error Handling

ForgeStruct distinguishes between expected domain failures and unexpected infrastructure or execution failures.

API endpoints translate known application exceptions into HTTP responses.

Worker execution classifies processing failures and persists retry or terminal outcomes through dedicated failure-transition services.

Unexpected iteration-level errors are logged by the worker runner so that the polling process can continue.

Sensitive internal exception details are not returned directly to API clients.

## 14. Security and Reliability Safeguards

The current architecture includes several reliability and security-oriented boundaries:

- Configurable upload size enforcement
- ASGI request-body limits enforced before JSON or multipart parsing (1 MiB for ordinary requests by default; upload file limit plus bounded multipart overhead)
- Chunked upload staging
- SHA-256 content verification
- Idempotent registration admission
- Durable registration operations
- Worker leases and renewal
- Fenced completion and failure transitions
- Verification of permanent storage content
- File asset availability checks before extraction
- Immutable transformation source assets and validation of generated outputs before publication
- Bounded CSV/JSON transformation parsing and serialization
- Source checksum verification, formula-safe XLSX output, escaped HTML rendering, and bounded transformed-output downloads
- Temporary processing copies
- Bounded DOCX parser admission and package/output limits
- Bounded XLSX parser admission, OOXML package validation, and cell/output limits
- Database foreign-key and uniqueness constraints
- Row locking during extraction persistence
- Cleanup of temporary processing resources
- Malware scanning before publication, with quarantine
- Durable, retried cleanup of interrupted uploads and discarded registrations
- API responses that avoid exposing internal file storage keys

Workspace authentication/authorization and basic health, metrics, and structured logging are implemented. M8 includes configurable per-project daily AI admission limits. The API also bounds request bodies before parsing, allowing the configured upload-file limit plus bounded multipart overhead on the upload route. M11 adds an operator-driven storage reconciliation command, a Compose deployment foundation, explicit production configuration checks, and runbooks. Parsers run in child processes, and on Linux the kernel enforces their CPU, memory, and file-access limits. Automated staging retention and malware scanning remain future work.

## 15. Current Architectural Limitations

The current implementation does not yet provide:

- OCR for scanned documents
- Image extraction and full layout/table semantics
- PDF extraction versioning
- Reprocessing and extraction history
- Multiple production storage providers
- Automated staging retention and cleanup policies
- Automatic worker/task repair beyond the existing lease and retry recovery
- Public self-registration and external identity-provider integration
- Kernel-enforced parser limits outside Linux
- AI embeddings and semantic search
- Semantic/vector retrieval; M9 provides lexical PostgreSQL full-text search only
- Full document intelligence workflows

These are known limitations rather than implicit capabilities. The M11 deployment and operational boundaries are documented in [`M11_PRODUCTION_READINESS.md`](M11_PRODUCTION_READINESS.md).

## 16. Planned Architectural Evolution

Future development may introduce:

- Additional file format processors
- Reusable asynchronous processing workflows
- Extraction versioning and reprocessing
- URL-prefix API versioning, when a condition in [section 11.9](#119-api-versioning) applies
- Additional permanent storage providers
- Storage/database reconciliation
- Automated staging cleanup
- Worker supervision and operational recovery
- General user self-registration and external identity-provider integration
- AI enrichment and embedding pipelines

New capabilities should reuse existing abstractions where appropriate without weakening established lifecycle, persistence, and transaction boundaries.

## 17. Architecture Decision Rule

New features should preserve the separation between file acquisition, durable registration, permanent storage, processing, persistence, and API delivery.

Before introducing a new module or abstraction, determine whether it:

1. Has a distinct responsibility.
2. Owns a clear lifecycle or transaction boundary.
3. Reduces coupling between existing modules.
4. Can be tested independently.
5. Solves a real requirement in the current roadmap.

ForgeStruct should evolve through explicit architectural boundaries rather than unnecessary abstraction or premature distribution into microservices.

## 18. Sprint 9 Identity and Operational Boundaries

Users are stored separately from workspace membership. A membership has one of four roles (`owner`, `admin`, `member`, or `viewer`); the reusable API authorization dependencies resolve the requested resource through its project/workspace before the route handler runs. An absent resource and a resource outside the caller's memberships return the same generic 404, while an in-workspace role denial returns 403. Auth/session reads use separate sessions from service-owned write transactions.

Passwords are hashed with Argon2id through `pwdlib`. Access tokens are HS256 JWTs issued with subject, issuer, issued-at, expiry, and access-token type claims; every authenticated request validates the token and re-reads the active user. Initial owners and additional users are provisioned by operator scripts rather than public registration endpoints.

HTTP request IDs and trusted tenant/resource IDs flow through context variables into a JSON formatter. The formatter only emits a fixed event name and approved operational fields; it omits raw message arguments, exception text, traceback, and arbitrary extras. The metrics endpoint requires authentication and exposes aggregate system counts; restrict it at ingress as well.

Readiness performs bounded PostgreSQL, Redis, and local-storage checks; liveness is process-only. PDF parsing is isolated to a spawned child process with input-byte, page-count, extracted-text-byte, and wall-time limits. Wall-time expiry triggers bounded termination attempts; a child that survives is retained by the process-wide PDF reaper with its process handle and result directory until confirmed exit. Parser execution admission and shutdown draining are process-wide and bounded, while caller cancellation does not release worker/input ownership. No hard memory/CPU quota or OS sandbox is implemented.

## 19. M6 Transformation Engine

`backend/app/services/transformation_engine.py` defines the shared deterministic transformation contract: explicit source and target formats, a transformation identifier, validated planning, registry-backed capability discovery, execution, output metadata, SHA-256, and provenance. Format-specific handlers are registered once; capability responses and generic UI actions are derived from that registry rather than maintaining a second capability matrix.

The supported transformations are XLSX → CSV, CSV → JSON, JSON → CSV, CSV → XLSX, JSON → XLSX, XLSX → JSON, JSON → HTML, and CSV → HTML. XLSX → CSV retains worksheet selection and serializes only persisted values. XLSX → JSON retains sparse coordinates and cached formula values without emitting formula expressions. CSV/JSON-to-XLSX writes untrusted values as spreadsheet text; JSON-to-CSV retains its formula-injection protections, and HTML adapters escape all source values and emit a restrictive content-security policy.

Project-authorized API requests admit work into the existing PostgreSQL processing-operation lifecycle. The processing worker dispatches by the persisted transformation identifier and reuses leases, fencing, retries, and failure diagnostics. Completion validates the registered result format, writes output through the configured storage abstraction and publication-intent flow, and records the output asset, transformation metadata, and provenance without modifying the source asset. Source bytes are checksum-verified before execution; downloads are authorized, size-bounded, and checksum-verified before delivery. Capability discovery, submission, status, and output retrieval remain project-scoped and authorization-protected.

The frontend discovers transformations from the capability API and provides conversion actions, configuration where relevant, shared pending/queued/running/completed/failed status monitoring, output metadata, retry-by-resubmission, and download. No inline preview is promised by the M6 API. Chaining, PDF/DOCX conversions, and conversions from HTML are intentionally outside the M6 contract.

## 20. AI Intelligence Boundary

AI is an optional interpretation layer over deterministic file and project processing. The core still owns file identification, parsing/extraction, hashes, validation, storage, authorization, operation lifecycle, and publication. `AI_PROVIDER=none` is the default and has no provider dependency; `AI_PROVIDER=gemini` selects the backend-only Gemini Interactions adapter. Application and domain code depend on provider-neutral Pydantic contracts and a registry/factory, not a provider SDK or response format.

AI work is admitted as `ProcessingOperationType.AI_ANALYSIS` and persisted in `ai_analyses`; it uses the shared PostgreSQL claim, lease renewal, generation fencing, retry classification, recovery, operator, and worker lifecycle. The worker commits its bounded evidence reads and closes the database transaction before any provider request. A validated structured result, selected-source provenance, context digest, provider/model, usage metadata, and completion time are written atomically with the operation's fenced completion. Invalid results, citations outside the selected source set, stale workers, and failed provider responses cannot be published as successful analysis.

Context selection is project-scoped and bounded. Existing deterministic PDF/DOCX/XLSX/CSV/TXT extraction and project inventory are preferred. If no stored extraction is available, only small checksum-verified UTF-8 prefixes of whitelisted text/config files are copied through the storage abstraction; binary files, archives, whole projects, and arbitrary paths are not sent. Credentials are excluded for sensitive filenames and redacted from excerpts. Context/output bytes, tokens, file count, request timeout, per-worker concurrency, and per-project daily request admission are capped. Provider keys are `SecretStr` configuration values and are sent only as a server-side authentication header; request bodies use `store=false`.

Result schemas distinguish observed facts from inferences and include confidence, source evidence references, recommendations, limitations, and provider metadata. Frontend rendering uses text nodes and labels AI output advisory. No tools, commands, or generated files are executed. This defense-in-depth reduces risk but cannot eliminate prompt injection or model mistakes; verify recommendations and follow the provider's current data-handling and quota terms. M8 does not implement embeddings, autonomous agents, other providers, global cross-worker concurrency coordination, or executable reconstruction.

## 21. M11 Production Deployment Foundation

The supported self-hosted topology is a Docker Compose modular monolith. A single Nginx container serves the built React/Vite SPA and proxies same-origin `/api` requests to FastAPI. PostgreSQL remains the authoritative source of durable application state; Redis supplies existing coordination and rate-limit infrastructure. Registration and processing are separate database-backed worker processes, not Celery workers, and no scheduler is required by the current application.

PostgreSQL and Redis attach to an internal data network plus a separate loopback-access bridge; their optional host ports bind only to `127.0.0.1`. FastAPI and the workers use named persistent volumes for permanent storage and durable staging; a shared writable lock volume supports the existing cross-process filesystem gates, while temporary parser work remains ephemeral. The API is dual-homed to the private data network and the proxy edge network. The processing worker also joins the edge network for optional outbound AI-provider requests; it has no published host port. Only the web container publishes public-facing host ports.

Compose migrations are an explicit one-shot release step (`docker compose run --rm migrate`) after PostgreSQL readiness and before application services start. Liveness is process-only, readiness checks PostgreSQL, Redis, and configured storage, and `/health/workers` reports database-backed availability for each worker type independently. Production configuration requires explicit signing secrets and host allowlisting; development-only secret prefixes and wildcard production hosts are rejected. Local HTTP is the default; HTTPS is enabled only with the documented certificate-mounted Nginx override.

## 22. Admission and Audit Boundaries

Each request passes these ASGI layers before a route handles it, from the outside in:

1. The request context assigns the request ID and logs the result.
2. The rate limit names the client by the signature of its token, or else by its source address, and counts it in Redis. It makes no database query. Without Redis, each process enforces its share of the limit from its own bounded counters, and refuses an identity that it cannot count. [Leases in Redis](M10_EXIT_CRITERIA.md#rate-limits-without-redis) show when all processes count there again.
3. Download admission limits simultaneous downloads of files, transformation results, reconstruction archives, and output packages. The slot is held until the response ends. Nginx response temporary-file spooling is disabled; bounded in-memory response buffering remains enabled. The response of the API therefore ends when the client has read all but what fits into the memory buffers.
4. The body limit bounds the size of a body and its minimum speed.
5. The host allowlist refuses unknown hosts.

The upload route then checks authentication, the role, the upload slots, and the free space before it reads the body.

Free space is checked where the write happens: in the upload route, the staging backend, and the storage backend. All three raise the same kind of error, which the API reports as `507`. The registration worker defers such a file, and the processing worker schedules a retry. PostgreSQL therefore still holds all accepted work while a volume is full. Each processing worker stores with its heartbeat whether its volumes have free space. An operator can retry an operation that ran out of attempts for lack of space only if the storage volume and all live processing workers have some. The retry increases the lease generation, so an earlier owner cannot write.

A service that makes a security-sensitive change adds its audit event to the same transaction, so the change and its record are committed together or not at all. Refused attempts change nothing and go to the application log. The application's database role owns the audit table, so the triggers that protect it are no barrier to someone who holds those credentials.
