
# ForgeStruct Data Flow

**Version:** 0.4
**Last Updated:** 2026-12-03
**Status:** Active Development

## 1. Purpose

This document describes how data moves through ForgeStruct's file lifecycle and current PDF extraction workflow.

It focuses on the implemented behavior rather than planned capabilities.

## 2. Main Data Flow

ForgeStruct separates file acquisition, registration, storage, processing, and persistence.

```text
Incoming File
     |
     v
Staging
     |
     v
File Registration
     |
     v
FileAsset Record
     |
     v
AVAILABLE
     |
     v
Format Detection
     |
     v
Processing
     |
     v
Extraction
     |
     v
Persistence
```

The PDF extraction endpoint currently executes extraction and persistence synchronously within the API request.

## 3. File Acquisition and Registration

### 3.1 Staging

An incoming file is first handled by the staging workflow.

The staging process prepares the file for registration and records the information required by subsequent lifecycle operations.

The staged file is not yet equivalent to a fully available file asset.

### 3.2 Registration

Registration creates the persistent file asset and associates it with the relevant project and ingestion context.

The file asset records:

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

## 4. File Format Detection

ForgeStruct uses content-based format detection.

The detector examines file content rather than trusting the original filename or declared media type.

Current recognized formats include:

- PDF
- ZIP
- PNG
- JPEG
- GIF
- UNKNOWN

This distinction matters because filenames and client-provided media types are not reliable proof of actual file content.

The detected format determines which processing workflow can accept the file.

## 5. PDF Extraction Request

Current endpoint:

```http
POST /files/{file_asset_id}/pdf-extraction
```

The request contains the file asset UUID in the URL.

The API obtains an asynchronous database session and invokes the PDF processing orchestrator.

### Request Flow

```text
HTTP Client
    |
    v
FastAPI Router
    |
    v
process_file_asset_pdf()
    |
    +----------------------+
    |                      |
    v                      v
extract_file_asset_pdf()   persist_pdf_extraction()
    |                      ^
    v                      |
PDF Extraction Result -----+
    |
    v
API Response
```

The persistence operation is executed only after extraction succeeds.

## 6. Asset Extraction Flow

The asset extraction service is responsible for retrieving the original file safely and preparing it for PDF parsing.

### 6.1 Asset Lookup

The service queries the database using the supplied asset UUID.

If no matching asset exists, it raises `FileAssetNotFoundError`.

### 6.2 Availability Validation

The service requires:

```text
FileAsset.status == AVAILABLE
```

An asset in another lifecycle state cannot proceed through this extraction workflow.

Unavailable assets raise `FileAssetNotAvailableError`.

### 6.3 Storage Resolution

The service reads the asset's recorded `storage_backend` and `storage_key`.

It resolves the storage implementation using the asset's backend identifier.

It does not assume that the globally configured default backend is necessarily the backend used by the asset.

### 6.4 Database Transaction Boundary

Asset lookup and storage information retrieval occur inside a short database transaction.

The transaction ends before storage copying and PDF parsing begin.

This avoids holding database locks or transactions open during potentially expensive file operations.

### 6.5 Temporary Copy

The service asks the storage backend to copy the stored object into a temporary local directory.

The original stored file remains unchanged.

The temporary copy provides a local path that can be passed to the PDF extraction engine.

### 6.6 Extraction and Cleanup

The extraction engine processes the temporary PDF.

The temporary directory is cleaned up when the operation exits, including when extraction raises an exception.

## 7. PDF Extraction Engine

The PDF extraction engine uses pypdf.

It accepts a local PDF path and returns a normalized result.

### 7.1 Result Structure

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

### 7.2 Extracted Metadata

The engine extracts:

- Title
- Author
- Subject
- Creator
- Producer

Metadata values may be absent.

### 7.3 Page Text

Each page is represented by:

- A one-based page number.
- Extracted text.

Pages without extractable text may contain an empty string.

The engine also records the total page count.

### 7.4 Validation and Failures

The extraction workflow rejects:

- Unsupported file content.
- Invalid or malformed PDF documents.
- Encrypted PDFs that cannot be processed.
- Missing source files.
- Non-regular source files.

These failures prevent persistence of a successful extraction record.

## 8. Extraction Persistence Flow

The persistence service converts the normalized extraction result into relational database records.

### 8.1 Asset Lock

The service retrieves the target asset using a row-level lock.

Conceptually:

```sql
SELECT *
FROM file_assets
WHERE id = :file_asset_id
FOR UPDATE;
```

The lock serializes competing persistence attempts for the same asset.

### 8.2 Validation

Before inserting data, the service verifies:

1. The asset exists.
2. The asset is `AVAILABLE`.
3. No extraction record already exists for the asset.

A failed validation aborts the transaction.

### 8.3 Parent Record

A `PdfExtraction` record stores:

- File asset relationship.
- PDF metadata.
- Page count.
- Timestamps.

### 8.4 Page Records

Each extracted page becomes a `PdfExtractionPage` record linked to its parent extraction.

The parent and page records are inserted in the same transaction.

### 8.5 Atomicity

The persistence service owns its database transaction.

If an insertion or constraint check fails, the transaction is rolled back.

This prevents a partially persisted extraction from being treated as successful.

## 9. Database Relationships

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

## 10. Transaction Ownership

The current service transaction convention is:

| Service | Database transaction |
|---|---|
| File registration | Owned by registration service |
| Asset extraction | Short transaction owned by asset extraction service |
| Extraction persistence | Owned by persistence service |

The PDF processing orchestrator coordinates these services but does not open an encompassing database transaction.

Callers must provide a session without an already active transaction to services that manage their own transaction.

Storage I/O and PDF parsing occur outside the asset lookup transaction.

## 11. API Response Flow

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

## 12. Error Flow

Expected domain failures are translated into HTTP responses.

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

## 13. Data Integrity and Safety

The current workflow applies several safeguards:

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

These safeguards protect the consistency of the file and extraction lifecycle.

## 14. Current Processing Boundaries

The current PDF workflow does not yet perform:

- OCR.
- Scanned-document text recognition.
- Image extraction.
- Table extraction.
- Embedding generation.
- AI summarization.
- Semantic indexing.
- Background PDF extraction jobs.
- Automatic extraction retries.
- Extraction versioning.

The current endpoint executes extraction directly in the request workflow.

Future asynchronous processing should preserve the same extraction and persistence boundaries while moving execution into the durable worker system.

## 15. Future Data Flows

Future milestones may introduce:

### Additional Document Formats

```text
FileAsset
    |
    v
Format Detection
    |
    +------> PDF Extraction
    |
    +------> DOCX Extraction
    |
    +------> XLSX Extraction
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

### AI Enrichment and Retrieval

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

## 16. Design Rule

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
