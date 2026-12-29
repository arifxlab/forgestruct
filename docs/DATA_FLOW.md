
# ForgeStruct Data Flow

**Version:** 0.6
**Last Updated:** 2026-12-15
**Status:** Active Development

## 1. Purpose

This document describes how data moves through ForgeStruct's current file registration lifecycle, PDF/DOCX/XLSX/CSV/TXT extraction workflows, registered file transformations, and optional AI analysis.

It focuses on implemented behavior rather than planned capabilities.

ForgeStruct separates:

- File upload and staging.
- Durable file registration.
- Permanent storage publication.
- File asset retrieval.
- Explicit document processing requests.
- Extraction result persistence.
- Transformation request and derived artifact persistence.
- Optional, evidence-bounded AI analysis through the durable processing worker.

File registration, PDF/DOCX/XLSX/CSV/TXT extraction, transformations, and AI analysis are separate workflows. Registering a file does not automatically trigger extraction, transformation, or AI analysis.

## 2. Main Data Flows

ForgeStruct currently has four primary data flows.

### 2.1 File Registration

```text
HTTP Upload
     |
     v
Multipart Upload
     |
     v
Durable Staging
     |
     v
Registration Admission
     |
     v
PostgreSQL Registration Operation
     |
     v
HTTP 202 Accepted
     |
     v
Registration Worker
     |
     v
Claim and Lease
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
AVAILABLE FileAsset
```

The upload request stages the incoming content and admits a durable registration operation. A separate worker performs the permanent registration workflow.

### 2.2 PDF, DOCX, XLSX, CSV, and TXT Extraction

```text
AVAILABLE FileAsset
       |
       v
POST /files/{file_asset_id}/pdf-extraction
or /files/{file_asset_id}/docx-extraction
or /files/{file_asset_id}/xlsx-extraction
or /files/{file_asset_id}/csv-extraction
or /files/{file_asset_id}/txt-extraction
       |
       v
API admission writes a durable ProcessingOperation to PostgreSQL
       |
       v
202 Accepted with operation status
       |
       v
Processing worker claims the operation
       |
       v
Asset lookup, recorded-backend temporary copy, and format-specific parsing
       |
       v
Persist extraction and complete operation
       |
       v
GET operation status or persisted format-specific extraction
```

The API request admits a durable processing operation and returns `202 Accepted`; it does not execute extraction synchronously. The existing processing worker claims and executes the supported extraction operations. Successful completion atomically persists format-specific results and shared source provenance under the existing lease fence. CSV rows and TXT lines are retrieved with bounded keyset pages; PDF pages, DOCX blocks/tables, and XLSX worksheet/cell data retain their suitable structures. This is distinct from the file-registration worker.

### 2.3 XLSX Worksheet-to-CSV Transformation

```text
AVAILABLE source FileAsset and completed XLSX extraction
       |
       v
POST /files/{file_asset_id}/xlsx-csv-transformations
  worksheet_id body + required Idempotency-Key header
       |
       v
Transformation request and ProcessingOperation in PostgreSQL
       |
       v
202 Accepted with transformation and operation status
       |
       v
Shared processing worker reads persisted worksheet and cell rows
       |
       v
Verified CSV object and distinct derived FileAsset
       |
       +----> GET /files/{file_asset_id}/xlsx-csv-transformations/{transformation_id}
       |
       +----> GET /files/{file_asset_id}/xlsx-csv-transformations/{transformation_id}/content
```

The POST body is `{ "worksheet_id": "<uuid>" }`. The API returns `202 Accepted` with the transformation ID, source and worksheet IDs, processing-operation ID and status, and a nullable output asset ID. The status endpoint returns request identity, operation status and attempt details, and output asset metadata when available. The content endpoint returns the CSV as a `text/csv` attachment only after successful completion. Submission requires source-asset writer access; status and content retrieval require source-asset reader access. A worksheet must belong to the completed extraction for the specified source asset.

The required `Idempotency-Key` is unique within the source asset's project. Repeating the key for the same source asset and worksheet returns the existing transformation; using it for a different source asset or worksheet in that project returns `409 Conflict`. Another project may use the same key independently. The project is derived from the source asset, not supplied by the caller.

The worker serializes only persisted cell values, ordered by row and column, retaining blank cells inside the persisted worksheet bounds. Output is UTF-8 without a BOM, follows RFC 4180 quoting, and uses CRLF row endings. Booleans are emitted as `TRUE` or `FALSE`; persisted date/time values retain their deterministic ISO-formatted text. Formula expressions are never emitted or evaluated: a formula uses only its cached value, and a missing cached result becomes an empty cell. Textual values that could be interpreted as formulas (`=`, `+`, `-`, or `@` after any leading whitespace or control characters) receive a leading apostrophe, including direct error text and cached formula errors; numeric values are not escaped.

The CSV is registered as a separate normal `FileAsset` in the same project. Its transformation record retains the source asset and worksheet provenance, while the source asset, source bytes, and persisted extraction rows remain unchanged.

### 2.4 Registry-backed file transformations

```text
Project-scoped capability discovery
       |
       v
POST /files/{file_asset_id}/transformations
  transformation_identifier + options + Idempotency-Key
       |
       v
Validate project permission, source format, and required XLSX extraction
       |
       v
Persist transformation + existing ProcessingOperation + storage intent
       |
       v
202 Accepted with PENDING operation status
       |
       v
Existing processing worker claims, leases, and fences the operation
       |
       +---- CSV/JSON: copy to a private temporary directory and checksum-verify
       +---- XLSX: load the completed, source-checksum-matched extraction rows
       |
       v
Execute the registered bounded adapter and validate declared output metadata
       |
       v
Publish through the existing storage-write-intent flow; persist derived asset
       |
       +----> GET /files/{file_asset_id}/transformations/{transformation_id}
       +----> GET /files/{file_asset_id}/transformations/{transformation_id}/content
```

All eight pairs share the same transformation record, durable operation, lease/fencing, retry, failure, publication, and provenance lifecycle. The output is a distinct file asset in the source project; the source asset and original bytes remain unchanged. The API requires writer permission for submission and reader permission for status/download, and returns a safe 404 for a transformation not belonging to the requested file. XLSX → JSON requires completed XLSX extraction and uses its persisted cells; formula expressions are not evaluated or exported.

The content endpoint serves only completed, available output assets whose project, media type, size, and SHA-256 match the transformation contract. It copies into a generated private temporary path, never a path from the request, and cleans it after response delivery. CSV/JSON inputs are validated by the selected adapter; HTML outputs are escaped text, not executable uploaded content.

### 2.5 Worker lifecycle and recovery

Both worker entrypoints register a process identity and lifecycle state in PostgreSQL. They report `ready` only after database registration succeeds, heartbeat at the configured interval, stop polling after `SIGINT`/`SIGTERM`, and record `stopping`/`stopped` as shutdown proceeds. A heartbeat older than the configured stale threshold is reported as stale; this diagnostic does not grant or revoke operation ownership.

Operation claims remain authoritative in the operation tables. A PostgreSQL transaction locks one eligible row, uses database time to validate lease expiry, and increments the fencing generation before returning the claim. Registration recoveries persist `recovery_count` and `last_recovered_at`; exhausted or incomplete registration records move to `needs_attention`. An expired processing lease is either reclaimed with a new owner and generation or moved to `needs_attention` when its attempt limit is exhausted. Retry schedules persist in `next_attempt_at`, so a worker restart does not reset due times. Stale workers cannot commit completion, failure, retry, or publication after their generation is superseded.

Platform operators can inspect the aggregate dashboard and paginated operation records, inspect one operation's safe failure and recovery details, schedule an eligible failed operation for retry, or recover an expired processing lease. These actions recheck state under a row lock; recovery does not bypass fencing or remove storage objects. Existing M2 storage write intents and cleanup remain responsible for reconciling interrupted publication.

### 2.6 Authenticated original file-content retrieval

```text
GET /files/{file_asset_id}/content
       |
       v
Require authenticated workspace reader
       |
       v
Load AVAILABLE FileAsset and recorded storage location
       |
       v
Inspect actual stored size/SHA-256 under object gate; enforce upload limit
       |
       v
Copy original bytes to generated private temporary path
       |
       v
Verify copied byte count and SHA-256 again
       |
       v
Return application/octet-stream attachment
  Cache-Control: private, no-store
  X-Content-Type-Options: nosniff
       |
       v
Remove temporary copy after response delivery
```

Missing, deleted, tombstoned, or cross-workspace assets return the same `404`. A missing stored object returns `404`; an integrity mismatch returns `409`. The route never exposes the storage key, never serves content inline, and never modifies the persistent original.

## 3. File Upload and Registration

### 3.1 Upload Endpoint

Current endpoint:

```http
POST /projects/{project_id}/files
```

The endpoint accepts a multipart upload containing:

- `upload`: the incoming file.
- `Idempotency-Key`: a request idempotency key.
- `ingestion_batch_id`: an optional ingestion batch identifier.

The endpoint streams file content into staging in 1 MiB chunks rather than requiring the entire upload to be held in application memory.

### 3.2 Durable Staging

The incoming file is first written to the configured staging storage.

Staging provides a durable intermediate location for content awaiting registration.

At this point, the staged object is not yet equivalent to an available permanent file asset.

The staging workflow preserves the information needed by the registration operation, including the staged object reference and content metadata.

### 3.3 Registration Admission

After staging, the API invokes the registration admission workflow.

Admission creates the durable registration operation in PostgreSQL and associates it with the relevant project and ingestion context.

The operation records the information required by the background worker to complete registration.

The API responds with:

```http
HTTP/1.1 202 Accepted
```

This response indicates that registration has been accepted for asynchronous processing. It does not mean that the file is already available.

### 3.4 Idempotency

The upload endpoint supports the `Idempotency-Key` request header.

An idempotency replay reuses the original registration operation rather than creating another registration for the same admitted request.

When a newly staged object is not needed because of an idempotency replay, the API performs best-effort cleanup of that unused staged object.

Idempotency conflicts and staging conflicts are handled as request-level failures rather than silently creating duplicate operations.

### 3.5 Registration Admission Failures

The upload workflow distinguishes expected failures, including:

| Failure | HTTP status |
|---|---:|
| Upload exceeds configured size limit | 413 |
| Project or ingestion batch does not exist | 404 |
| Archived or non-writable project state | 409 |
| Idempotency conflict | 409 |
| Staging conflict | 409 |
| Invalid metadata or idempotency key | 422 |
| Registration outcome could not be confirmed | 503 |

The exact response depends on the failure raised by the admission workflow.

A database error during admission does not show whether PostgreSQL committed the registration. The API therefore checks with a new database session before it touches the staged object:

- If the registration committed, the API returns it with `202 Accepted`.
- If it did not commit, the API deletes the staged object and reports the original error. The same `Idempotency-Key` can be used again.
- If the outcome cannot be established, the API keeps the staged object and returns `503` with `Retry-After`. Repeating the upload with the same `Idempotency-Key` returns the committed registration or creates it. Orphan cleanup later reclaims a kept object that no registration owns.

## 4. Background File Registration

### 4.1 Separate Worker Process

File registration is performed by a separate worker process.

The worker can be started independently:

```powershell
uv run python -m backend.app.workers.registration
```

Starting the FastAPI application does not automatically start the registration worker.

The worker continuously polls for eligible registration operations.

### 4.2 Operation Claiming

The worker claims an eligible registration operation before processing it.

The claim establishes ownership through a worker identity and lease.

The lease allows the system to distinguish an operation currently being processed from one that may need to be recovered after a worker interruption.

### 4.3 Lease Renewal

The worker maintains its lease while processing.

Lease ownership is important because an expired or superseded worker must not be allowed to complete an operation after another worker has taken responsibility.

The registration workflow uses lease ownership and fencing checks to protect state transitions.

### 4.4 Staging Verification

Before publishing the permanent object, the worker verifies the staged content and its recorded metadata.

The worker uses the staged object reference associated with the registration operation.

A missing or inconsistent staged object prevents successful registration.

### 4.5 Permanent Storage Publication

After staging verification, the worker publishes the content to the configured permanent storage backend.

The permanent storage operation uses the storage abstraction rather than embedding filesystem-specific behavior into the registration workflow.

The staged object and permanent object have separate responsibilities:

- Staging holds content awaiting registration.
- Permanent storage holds the registered file content.

### 4.6 Storage Verification

After publication, the worker verifies the permanent object.

Verification includes:

- Storage object identity.
- Content size.
- SHA-256 checksum.

The worker does not treat publication alone as sufficient evidence of successful registration.

### 4.7 Registration Completion

After successful storage verification, the worker completes the registration operation and updates the associated file asset lifecycle state.

The file asset becomes available for downstream processing when registration completes successfully.

The worker then deletes the staged copy. If that step is interrupted or fails, PostgreSQL still shows a completed operation with an unpurged staging intent, and the registration worker retries the cleanup until it succeeds. See "Interrupted staging cleanup after registration" in `docs/OPERATIONS.md`.

### 4.8 Failure Classification and Retry

The registration worker classifies failures and records the corresponding operation outcome.

The workflow distinguishes retryable failures from integrity-related failures.

Retry handling includes backoff and jitter.

Lease ownership and fencing checks protect the operation from stale worker completion attempts.

The worker also supports recovery when a matching permanent object already exists, avoiding unnecessary publication during certain interrupted workflows.

### 4.9 Worker Runtime Behavior

The worker runner:

- Uses a unique worker identity.
- Polls at a configured interval.
- Handles shutdown signals.
- Logs iteration-level exceptions.
- Continues polling after recoverable iteration-level errors.
- Disposes its database engine during shutdown.

The application provides a worker process, but deployment-managed supervision and automatic process restart policies are not yet implemented by ForgeStruct itself.

## 5. Registration and Asset Retrieval APIs

### 5.1 Registration Status

Current endpoint:

```http
GET /projects/{project_id}/file-registrations/{operation_id}
```

This endpoint retrieves the registration operation associated with the project.

It allows clients to inspect registration progress without keeping the original upload request open.

The registration response includes the storage backend identifier when available.

### 5.2 File Asset Retrieval

Current endpoint:

```http
GET /files/{file_asset_id}
```

This endpoint retrieves the registered file asset.

The asset response exposes the asset's public metadata and lifecycle information.

Internal storage details such as the storage key are not exposed by this response.

### 5.3 File Asset Data

The persisted file asset includes:

| Field | Purpose |
|---|---|
| `id` | Unique asset identifier |
| `project_id` | Owning project |
| `ingestion_batch_id` | Related ingestion batch |
| `registration_operation_id` | Registration operation |
| `original_filename` | Original uploaded filename |
| `original_extension` | Original filename extension |
| `declared_media_type` | Client-declared media type |
| `size_bytes` | Stored object size |
| `sha256` | Content checksum |
| `storage_backend` | Storage implementation identifier |
| `storage_key` | Object identifier within storage |
| `status` | Current lifecycle state |

The file asset becomes eligible for downstream processing when its status is `AVAILABLE`.

## 6. File Format Detection

ForgeStruct uses content-based format detection.

The detector examines file content rather than trusting the original filename or declared media type.

Current recognized formats include:

- PDF
- DOCX (verified OOXML package parts)
- XLSX (verified workbook content types and relationships)
- ZIP
- PNG
- JPEG
- GIF
- Plain text (UTF-8, or UTF-16 with a byte order mark)
- UNKNOWN

XLSM, XLTX, and XLSB are recognized only to reject them by name.

The detector checks in this order and stops at the first match:

1. A PDF signature at the start of the file.
2. A ZIP signature. DOCX and XLSX must also prove their package structure. A damaged, encrypted, or oversized package stays `zip`.
3. A PNG, JPEG, or GIF signature.
4. A complete PDF that starts in the first kilobyte behind leading junk. The last kilobyte must contain `startxref`, a number, and `%%EOF` in this order. In addition, one of two things must be true: the number leads to the cross-references of the file, counted from the header or from the start of the file, or an object follows the header. The first proof has no limit on the comments or white space before the first object; the cross-references must open within the 2 KiB read there, which leaves at least 1 KiB behind any header. The second keeps PDFs whose number is wrong: the version must be alone on its line except for a comment, the first object must start within the first 4 KiB of the file, and its opening (number, generation, `obj`, and the start of its value) must be complete within the first 5 KiB. Text that only mentions these markers does not match. Detection of such a file reads at most 8 KiB, whatever its size: the 1 KiB header, the 4 KiB after it, 1 KiB at the end, and 2 KiB at the position. This does not apply if the file starts with the signature of another known format. An archive or program that contains a PDF is therefore not a PDF.
5. Text.
6. Otherwise `unknown`.

The answer depends only on the content and the configured limits. Damaged content always gets an answer; `FileDetectionError` means that the file could not be read. During registration, `classify_file` refines this answer for display and filtering and compares it with the extension.

This distinction matters because filenames and client-provided media types are not reliable proof of actual file content.

Format detection identifies the content type that a processing workflow may accept.

Registration and format detection should not be interpreted as an automatic extraction pipeline. PDF, DOCX, and XLSX extraction require explicit API requests.

## 7. Extraction Requests

PDF, DOCX, and XLSX extraction are explicit requests; registration alone does not start a processor.

### 7.1 PDF Extraction Request

Current endpoint:

```http
POST /files/{file_asset_id}/pdf-extraction
```

The request contains the file asset UUID in the URL.

The API authorizes the caller and records a durable processing operation in PostgreSQL. It returns `202 Accepted` with the operation identifier and status; the separate processing worker later runs the extraction and persistence workflow.

### Request Flow

```text
HTTP Client
    |
    v
FastAPI Router and workspace authorization
    |
    v
admit_pdf_extraction()
    |
    v
ProcessingOperation in PostgreSQL
    |
    +---> HTTP 202 operation response
    |
    v
Processing worker claims operation
    |
    v
process_file_asset_pdf()
    |
    +--> extract_file_asset_pdf() --> PDF extraction result
    |                                  |
    +----------------------------------v
                         persist_pdf_extraction()
                                  |
                                  v
                         completed operation/result
                                  |
                                  v
                 GET operation status or PDF result
```

Extraction persistence occurs only after parsing succeeds. Results are retrieved separately through the PDF, DOCX, or XLSX GET endpoints; the API admission request does not wait for parsing.

The API request and processing workflow are asynchronous: the client receives an accepted operation and retrieves its status or result later.

### 7.2 DOCX Extraction Request

The authorized endpoint `POST /files/{file_asset_id}/docx-extraction` admits a `docx_extraction` operation and returns `202 Accepted`. The shared worker resolves the asset's recorded storage backend, copies the original into a private temporary directory, parses the DOCX on a bounded thread pool, and atomically persists core properties and ordered paragraphs, headings, and table cells while completing the fenced operation. Clients poll `GET /processing-operations/{operation_id}` and retrieve results from `GET /files/{file_asset_id}/docx-extraction`.

### 7.3 XLSX Extraction Request

`POST /files/{file_asset_id}/xlsx-extraction` admits `xlsx_extraction` through the same PostgreSQL operation table and shared worker, returning `202 Accepted`. The worker resolves the asset's recorded storage backend and parses a temporary copy. `GET /files/{file_asset_id}/xlsx-extraction` returns workbook metadata and ordered worksheet metadata; `GET /files/{file_asset_id}/xlsx-extraction/worksheets/{worksheet_id}/cells` returns keyset-paginated cells ordered by row and column. The worksheet query is scoped through the supplied file asset and authorized workspace. Clients poll the unchanged `GET /processing-operations/{operation_id}` endpoint.

The package is validated independently during processing: required content types and relationships, internal relationship targets, worksheet parts, duplicate ZIP entries, safe paths, encryption flags, external relationships, entry count, compressed input size, declared and observed expanded size, XML nesting, and shared-string resources are checked. Worksheet XML is streamed; declared dimensions are ignored. Formula text and optional workbook-stored cached results are returned without evaluating formulas.

## 8. Asset Extraction Flow

The asset extraction services retrieve the original file safely and prepare it for PDF, DOCX, or XLSX parsing.

### 8.1 Asset Lookup

The service queries the database using the supplied asset UUID.

If no matching asset exists, it raises `FileAssetNotFoundError`.

### 8.2 Availability Validation

The service requires:

```text
FileAsset.status == AVAILABLE
```

An asset in another lifecycle state cannot proceed through this extraction workflow.

Unavailable assets raise `FileAssetNotAvailableError`.

### 8.3 Storage Resolution

The service reads the asset's recorded `storage_backend` and `storage_key`.

It resolves the storage implementation using the asset's backend identifier.

It does not assume that the globally configured default backend is necessarily the backend used by the asset.

### 8.4 Database Transaction Boundary

Asset lookup and storage information retrieval occur inside a short database transaction.

The transaction ends before storage copying and PDF parsing begin.

This avoids holding database locks or transactions open during potentially expensive file operations.

### 8.5 Temporary Copy

The service asks the storage backend to copy the stored object into a temporary local directory.

The original stored file remains unchanged.

The temporary copy provides a local path for the format-specific extraction engine.

### 8.6 Extraction and Cleanup

The extraction engine processes the temporary PDF after the processing worker has admitted the parser execution.

Before parser admission, the caller owns the temporary directory and cleans it if copying or admission fails. Cancellation during an asynchronous storage copy waits for that copy operation to finish before cleanup. Successful parser admission transfers ownership to the process-wide parser execution registry; caller cancellation, lease loss, and operation failure do not delete the directory while parser work may still use it. The registry releases it after the worker finishes, or after a surviving child is confirmed exited and reaped by the single PDF reaper.

For DOCX, parser admission transfers temporary-directory cleanup to the parser thread's completion callback. A cancellation or timeout can return control to the worker while the thread finishes; the copy remains available until parsing stops. The thread pool is bounded, parsing stays off the async worker event loop, and lease renewal continues on that loop. A timed-out thread cannot be forcibly terminated and DOCX parsing has no hard OS memory/CPU cap.

For XLSX, the process-wide bounded parser pool also transfers temporary-directory ownership and its admission slot to the actual parser future. Cancellation or timeout does not terminate the running thread or release either resource early. `openpyxl` is opened with `read_only=True` and closed in all paths; package parts and worksheet cells are independently validated/streamed. Shared strings and workbook structures still consume memory, and per-process limits multiply across replicas; there is no hard CPU/memory isolation.

## 9. PDF Extraction Engine

The PDF extraction engine uses pypdf.

It accepts a local PDF path and returns a normalized result.

### 9.1 Result Structure

The result contains:

```python
@dataclass(frozen=True, slots=True)
class PdfPageText:
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class PdfMetadata:
    title: str | None
    author: str | None
    subject: str | None
    creator: str | None
    producer: str | None


@dataclass(frozen=True, slots=True)
class PdfExtractionResult:
    metadata: PdfMetadata
    page_count: int
    pages: tuple[PdfPageText, ...]
```

### 9.2 Extracted Metadata

The engine extracts:

- Title
- Author
- Subject
- Creator
- Producer

Metadata values may be absent.

### 9.3 Page Text

Each page is represented by:

- A one-based page number.
- Extracted text.

Pages without extractable text may contain an empty string.

The engine also records the total page count.

### 9.4 Validation and Failures

The extraction workflow rejects:

- Unsupported file content.
- Invalid or malformed PDF documents.
- Encrypted PDFs that cannot be processed.
- Missing source files.
- Non-regular source files.

These failures prevent persistence of a successful extraction record.

## 10. Extraction Persistence Flow

The persistence service converts the normalized extraction result into relational database records.

### 10.1 Asset Lock

The service retrieves the target asset using a row-level lock.

Conceptually:

```sql
SELECT *
FROM file_assets
WHERE id = :file_asset_id
FOR UPDATE;
```

The lock serializes competing persistence attempts for the same asset.

### 10.2 Validation

Before inserting data, the service verifies:

1. The asset exists.
2. The asset is `AVAILABLE`.
3. No extraction record already exists for the asset.

A failed validation aborts the transaction.

### 10.3 Parent Record

A `PdfExtraction` record stores:

- File asset relationship.
- PDF metadata.
- Page count.
- Timestamps.

### 10.4 Page Records

Each extracted page becomes a `PdfExtractionPage` record linked to its parent extraction.

The parent and page records are inserted in the same transaction.

### 10.5 Atomicity

The persistence service owns its database transaction.

If an insertion or constraint check fails, the transaction is rolled back.

This prevents a partially persisted extraction from being treated as successful.

## 11. Database Relationships

```text
FileAsset
    |
    | 1 : 0..1
    v
PdfExtraction
    |
    | 1 : N
    v
PdfExtractionPage
```

### FileAsset to PdfExtraction

A file asset can have zero or one persisted PDF extraction.

The unique constraint on `pdf_extractions.file_asset_id` enforces this relationship.

### PdfExtraction to PdfExtractionPage

An extraction can have multiple page records.

The database enforces uniqueness of page numbers within an extraction.

### Deletion Behavior

Foreign keys use cascading deletion:

- Deleting a file asset removes its extraction.
- Deleting an extraction removes its page records.

This preserves referential integrity.

## 12. Transaction Ownership

The current service transaction convention is:

| Service or operation | Database transaction |
|---|---|
| Registration admission | Owned by the admission workflow |
| Registration worker operations | Owned by the worker's database operations |
| Asset extraction | Short transaction owned by asset extraction service |
| Extraction persistence | Owned by persistence service |

The PDF processing orchestrator coordinates extraction and persistence but does not open an encompassing database transaction.

Callers must provide a session without an already active transaction to services that manage their own transaction.

Storage I/O and PDF parsing occur outside the asset lookup transaction.

The registration worker uses durable operation state and lease ownership to coordinate work across separate process executions.

## 13. API Response Flow

After successful persistence, the API serializes the extraction record and its pages.

Successful response:

```http
HTTP/1.1 201 Created
Content-Type: application/json
```

Example response shape:

```json
{
  "id": "extraction-uuid",
  "file_asset_id": "file-asset-uuid",
  "title": "Example Document",
  "author": "Example Author",
  "subject": null,
  "creator": "Example Creator",
  "producer": "Example Producer",
  "page_count": 2,
  "pages": [
    {
      "page_number": 1,
      "text": "First page content"
    },
    {
      "page_number": 2,
      "text": "Second page content"
    }
  ]
}
```

The UUID strings and metadata above are illustrative placeholders, not fixed application values.

## 14. Error Flow

Expected PDF domain failures are translated into HTTP responses.

| Failure | HTTP status |
|---|---:|
| Asset does not exist | 404 |
| Asset is not available | 409 |
| Extraction already exists | 409 |
| Unsupported document format | 415 |
| Invalid PDF | 422 |
| Encrypted PDF | 422 |
| Other PDF extraction failure | 422 |
| Invalid UUID path parameter | 422 |

Failed extraction does not create a successful persisted extraction record.

File registration has its own admission and worker failure handling. Registration failures are recorded against the durable registration operation rather than being treated as PDF extraction failures.

## 15. Data Integrity and Safety

The current workflows apply several safeguards.

### File Registration

- Multipart streaming rather than loading the entire upload into memory.
- Durable staging before registration completion.
- Idempotency support for upload admission.
- Durable registration operations in PostgreSQL.
- Worker claiming and lease ownership.
- Lease renewal and fencing checks.
- Staging metadata verification.
- Permanent storage publication through a storage abstraction.
- Size and SHA-256 verification after publication.
- Classified worker failures and retry handling.

### PDF Extraction

- Content-based file detection.
- Asset lifecycle validation.
- Storage backend resolution from asset metadata.
- Temporary copies instead of direct modification of original objects.
- Temporary resource cleanup.
- Row-level locking during persistence.
- Unique extraction ownership per asset.
- Unique page numbers within an extraction.
- Foreign key constraints and cascading deletion.
- Atomic persistence of extraction and page records.

### DOCX Extraction

- Recognition by required OOXML package members and the DOCX main-part content type; arbitrary ZIP files remain ZIP.
- Explicit, authorized admission to the shared durable processing-operation worker.
- Recorded-backend storage resolution and a temporary copy that preserves the permanent original.
- Bounded thread-pool parsing, with archive entry/expanded-byte, output-byte, block, table-cell, and wait-time limits.
- Ordered paragraph, heading, and table-cell persistence with core properties.
- Lease-fenced atomic persistence and operation completion; cancellation does not delete parser-owned temporary input.

### XLSX Extraction

- Content detection checks XLSX-specific content types and workbook/worksheet relationships; DOCX, XLSM, XLTX, XLSB, arbitrary ZIP, and other OOXML packages remain distinct or unsupported.
- Explicit, authorized admission to the shared durable processing-operation worker.
- A recorded-backend temporary copy preserves the permanent original; extraction does not modify the uploaded asset.
- Read-only `openpyxl` workbook metadata access plus independently validated streaming of worksheet XML; formulas are not calculated and cached values are explicitly workbook-stored.
- Normalized workbook, ordered worksheet, and typed cell persistence with bounded cell batches in the fenced completion transaction.
- Separate authorized result and keyset-paginated cell routes; worksheet IDs are scoped through the requested asset.
- Application limits include 100 MiB input, 4,096 ZIP entries, 128 MiB expanded archive, 256 worksheets, 100,000 physical cells, 20 MiB output, and a 120-second wait. These are not hard process memory/CPU limits.

## 16. Current Processing Boundaries

The current implementation does not yet perform:

- OCR.
- Scanned-document text recognition.
- Image extraction.
- Full table interpretation and layout analysis beyond DOCX table-cell text.
- Embedding generation.
- AI summarization.
- Semantic indexing.
- Automatic PDF extraction retries.
- Extraction versioning.
- Deployment-managed worker supervision and restart policies.
- Automated storage/database reconciliation.

The registration worker and the shared PDF/DOCX/XLSX processing worker have separate responsibilities.

Future format processors should reuse the established durable processing worker and storage boundaries without coupling extraction to file registration.

## 17. Future Data Flows

Future milestones may introduce:

### Additional Document Formats

```text
FileAsset
    |
    v
Format Detection
    |
    +------> Other Extractors
```

### Transformation

```text
Extracted Content
       |
       v
Transformation Pipeline
       |
       v
Normalized Output
       |
       v
Stored Artifact
```

### Search, Embeddings, and Retrieval

```text
Normalized Content
       |
       v
AI Enrichment
       |
       v
Structured Results
       |
       v
Chunking and Embeddings
       |
       v
Vector / Search Storage
       |
       v
Retrieval
```

These are planned flows, not current implementation claims.

## 18. Design Rule

Every new data flow should make the following explicit:

1. What initiates the operation?
2. Which service owns the business logic?
3. Which component owns each resource?
4. Where do database transactions begin and end?
5. What data is persisted?
6. What happens when processing fails?
7. How are temporary resources cleaned up?
8. What prevents duplicate or inconsistent results?

A data flow is complete only when its success and failure paths are both understood and tested.

## 19. Sprint 9 Authentication and Operational Flows

### Authentication and workspace authorization

```text
POST /auth/login
       |
       v
Email normalization + Argon2id password verification
       |
       v
Signed HS256 access JWT (issuer + expiry)
       |
       v
Bearer token on tenant API request
       |
       v
Active user lookup + workspace membership/role check
       |
       +---- no membership/resource ----> generic 404
       +---- insufficient role ----------> 403
       |
       v
Authorized API handler and existing service transaction
```

The authorization dependency resolves project/file/operation ownership through the existing relational links and does not take over service transaction ownership. It protects all tenant routes currently registered in `backend.app.main`; new routes must add an appropriate reader/writer/manager dependency.

### Bounded PDF parser

```text
Stored immutable original
       |
       v
Temporary processing copy
       |
       v
Spawned parser process -- limits: input bytes, pages, text output, wall time
       |                                         |
       +---------------- bounded result ---------+
       |
       +---- limit/timeout ----> safe permanent failure classification
```

Timeout triggers bounded terminate/kill attempts, not a guarantee of termination. A surviving child and its result directory remain explicitly owned by the PDF reaper; its process handle is closed and directory removed only after exit and join are confirmed. Parser admission is process-wide and bounded to four workers and eight total running-plus-queued executions; overflow is rejected immediately as a retryable infrastructure failure. Shutdown closes admission before a bounded drain, and expiry leaves unresolved execution and child records owned. The configured drain is not a hard process-exit bound: `asyncio.run()` only shuts down its default executor, while Python may wait for custom executor threads during interpreter shutdown. There is no OS-level hard memory/CPU cap or sandbox.

### Request and operation telemetry

HTTP requests receive or generate a UUID correlation ID. Contextual workspace/project/file/operation IDs are attached only from trusted authorization and worker state. Retry/failure transition events are emitted after the fenced state update commits; `/health/metrics` reads aggregate PostgreSQL status, retry, age, duration, and expired-lease values.

## 20. M8 AI Analysis Flow

```text
Authenticated workspace writer
       |
       v
POST /ai/projects/{project_id}/ai-analyses
       |
       +--> authorize project + validate selected file IDs
       +--> lock project and available source rows
       +--> idempotency + per-project daily admission limit
       |
       v
AIAnalysis provenance row + ProcessingOperation(AI_ANALYSIS, pending)
       |
       +--> HTTP 202; normal upload/extraction is not blocked
       |
       v
Existing processing worker claims operation with PostgreSQL lease/generation
       |
       +--> short project/file/extraction/inventory reads
       +--> existing deterministic evidence preferred
       +--> otherwise small whitelisted UTF-8 excerpt, checksum checked via storage adapter
       +--> redact secrets, bound context bytes, close DB transaction
       |
       v
Provider-neutral request (untrusted evidence + no tools)
       |
       +--> Gemini Interactions API (`store=false`) or test-only deterministic provider
       |
       v
Pydantic response validation + evidence-source citation validation
       |
       v
Fenced transaction stores validated result and completes operation atomically
       |
       +--> provider failures use existing persisted retry/terminal state
       +--> stale lease cannot publish; source deletion fences/cancels and clears result
       |
       v
Authorized project list/detail APIs and project-files AI panel
```

Admission stores selected source IDs, filenames, hashes, request fingerprint, and the durable operation association; it does not persist raw prompt or complete extracted content. The worker recomputes context and its digest from the currently available source and stored deterministic extraction. Provider calls occur outside database transactions. A result is accepted only when the analysis kind and all evidence IDs match the admitted request; validated output, provider/model, usage metadata, context digest, and completion time are persisted in the same fenced transaction as operation completion.

Project and file authorization are enforced before admission and retrieval. Provider diagnostics use a separate platform-operator-only endpoint; ordinary project members receive only the current AI capability state. AI results are advisory, all uploaded text/filenames/inventory paths are treated as untrusted data, and no generated command, code, or reconstruction instruction is executed.
