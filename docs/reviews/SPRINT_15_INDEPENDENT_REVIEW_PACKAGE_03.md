# Backend Evidence II — Shared Worker, Fencing, Completion, Migration, Activity

This appendix contains the complete migration, the relevant tracked diffs that extend shared processing, and the source sections that establish worker/lease and activity behavior. Existing shared infrastructure is referenced at its repository path; those files were not edited by Sprint 15.

## Shared-worker flow

`backend/app/services/processing_operation_worker.py::ProcessingOperationWorker.run_once` claims at most one eligible durable operation using `claim_next_processing_operation`, then passes that claim to `ProcessingOperationExecutor.process_claim`. The worker itself was not changed. Its core is:

```python
async def run_once(self) -> ProcessingExecutionResult | None:
    """Claim one eligible operation and pass it to the fenced executor."""

    async with self._session_factory() as session:
        claim: ProcessingClaim | None = await claim_next_processing_operation(
            session,
            worker_id=self._worker_id,
            lease_seconds=self._settings.processing_worker_lease_seconds,
            settings=self._settings,
        )

    if claim is None:
        return None

    try:
        return await self._executor.process_claim(claim)
    except Exception:
        raise ProcessingOperationExecutionError(claim.operation_id) from None
```

The claim service (`backend/app/services/processing_operation_claim.py`) selects pending, due retry-wait, or expired processing rows, locks with `FOR UPDATE SKIP LOCKED`, increments the attempt and lease generation, records owner/expiry, and returns a `ProcessingClaim`. There is no CSV-specific queue or worker. The existing generic claim path admits the new enum value.

## Complete relevant executor diff

`git diff -- backend/app/services/processing_operation_executor.py`:

```diff
@@
 from backend.app.core.config import Settings
 from backend.app.models.enums import ProcessingOperationType
+from backend.app.services.csv_asset_extraction import extract_file_asset_csv
+from backend.app.services.csv_extraction import (
+    CsvExtractionResult,
+    CsvMalformedError,
+    CsvResourceLimitError,
+    CsvUnsupportedEncodingError,
+)
 from backend.app.services.docx_asset_extraction import extract_file_asset_docx
@@
 def _classify_failure(
     error: Exception,
     operation_type: ProcessingOperationType = ProcessingOperationType.PDF_EXTRACTION,
 ) -> tuple[ProcessingFailureDisposition, str, str]:
+    if operation_type == ProcessingOperationType.CSV_EXTRACTION:
+        if isinstance(error, CsvResourceLimitError):
+            return (
+                ProcessingFailureDisposition.PERMANENT,
+                error.error_code,
+                "CSV exceeded a configured processing resource limit.",
+            )
+        if isinstance(error, CsvUnsupportedEncodingError):
+            return (
+                ProcessingFailureDisposition.PERMANENT,
+                "CSV_UNSUPPORTED_ENCODING",
+                "CSV input must use UTF-8 encoding.",
+            )
+        if isinstance(error, CsvMalformedError):
+            return (
+                ProcessingFailureDisposition.PERMANENT,
+                "CSV_MALFORMED",
+                "CSV input is malformed or contains unsupported data.",
+            )
+        if isinstance(
+            error,
+            (
+                FileAssetNotFoundError,
+                FileAssetNotAvailableError,
+                ProcessingCompletionAlreadyExistsError,
+                ProcessingCompletionAssetNotAvailableError,
+                ProcessingCompletionAssetNotFoundError,
+                IntegrityError,
+            ),
+        ):
+            return (
+                ProcessingFailureDisposition.INTEGRITY,
+                "CSV_EXTRACTION_INTEGRITY_ERROR",
+                "CSV extraction could not complete because its file or result is inconsistent.",
+            )
+        return (
+            ProcessingFailureDisposition.RETRYABLE,
+            "CSV_EXTRACTION_FAILED",
+            "CSV extraction processing failed.",
+        )
+
     if operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION:
@@
             ProcessingOperationType.DOCX_EXTRACTION.value,
             ProcessingOperationType.XLSX_EXTRACTION.value,
             ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value,
+            ProcessingOperationType.CSV_EXTRACTION.value,
@@
         | DocxExtractionResult
         | XlsxExtractionResult
         | XlsxCsvTransformationResult
+        | CsvExtractionResult
@@
                 return await extract_file_asset_xlsx(
@@
                 )
+            if claim.operation_type == ProcessingOperationType.CSV_EXTRACTION.value:
+                return await extract_file_asset_csv(
+                    session,
+                    claim.file_asset_id,
+                    self._settings,
+                )
             if claim.operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value:
```

The executor keeps the existing lease-renewal task active while extraction runs. It routes CSV results through the same completion service as PDF/DOCX/XLSX. Known parser/limit failures map to permanent safe codes; unexpected storage/worker errors map to retryable `CSV_EXTRACTION_FAILED`; consistency/integrity errors map to `needs_attention` through the shared failure service. Error messages are static safe summaries, not exception reprs or CSV contents.

## Lease fencing and atomic completion evidence

`backend/app/services/processing_operation_completion.py` now accepts `CsvExtractionResult` and adds CSV rows within its existing transaction. Its pre-existing update performs the final lease fence before writing results:

```python
update(ProcessingOperation)
.where(
    ProcessingOperation.id == claim.operation_id,
    ProcessingOperation.file_asset_id == claim.file_asset_id,
    ProcessingOperation.operation_type == operation_type,
    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
    ProcessingOperation.lease_generation == claim.lease_generation,
    ProcessingOperation.lease_owner == claim.lease_owner,
    ProcessingOperation.lease_expires_at > func.clock_timestamp(),
)
.values(
    status=ProcessingOperationStatus.COMPLETED,
    lease_owner=None,
    lease_expires_at=None,
    next_attempt_at=None,
    last_error_code=None,
    last_error=None,
    last_attempt_finished_at=func.clock_timestamp(),
)
.returning(ProcessingOperation.id)
```

If the fence returns no operation row, the service raises `ProcessingCompletionLeaseLostError`. The operation update, asset validation, result uniqueness check, extraction metadata insert, and row batches all occur under the same `async with session.begin()` transaction. Thus status cannot commit as completed separately from results; an exception rolls back every write. Rows are inserted with sequence numbers beginning at one, in batches of 250, preserving parsed strings as JSON arrays.

### Complete relevant completion-service diff

`git diff -- backend/app/services/processing_operation_completion.py` (all CSV-related hunks):

```diff
 from sqlalchemy.ext.asyncio import AsyncSession

+from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
 from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
@@
 from backend.app.models.xlsx_extraction import (
     XlsxExtraction,
     XlsxExtractionCell,
     XlsxExtractionWorksheet,
 )
+from backend.app.services.csv_extraction import CsvExtractionResult
@@
 _XLSX_CELL_INSERT_BATCH_SIZE = 500
+_CSV_ROW_INSERT_BATCH_SIZE = 250
@@
 async def complete_processing_operation(
     session: AsyncSession,
     claim: ProcessingClaim,
-    result: PdfExtractionResult | DocxExtractionResult | XlsxExtractionResult,
-) -> PdfExtraction | DocxExtraction | XlsxExtraction:
+    result: PdfExtractionResult | DocxExtractionResult | XlsxExtractionResult | CsvExtractionResult,
+) -> PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction:
@@
         ProcessingOperationType.PDF_EXTRACTION,
         ProcessingOperationType.DOCX_EXTRACTION,
         ProcessingOperationType.XLSX_EXTRACTION,
+        ProcessingOperationType.CSV_EXTRACTION,
@@
-        extraction_model = (
-            PdfExtraction
-            if operation_type == ProcessingOperationType.PDF_EXTRACTION
-            else (
-                DocxExtraction
-                if operation_type == ProcessingOperationType.DOCX_EXTRACTION
-                else XlsxExtraction
-            )
-        )
-        existing_extraction_id = await session.scalar(
-            select(extraction_model.id).where(extraction_model.file_asset_id == claim.file_asset_id)
-        )
+        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
+            existing_extraction_id = await session.scalar(
+                select(PdfExtraction.id).where(PdfExtraction.file_asset_id == claim.file_asset_id)
+            )
+        elif operation_type == ProcessingOperationType.DOCX_EXTRACTION:
+            existing_extraction_id = await session.scalar(
+                select(DocxExtraction.id).where(DocxExtraction.file_asset_id == claim.file_asset_id)
+            )
+        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
+            existing_extraction_id = await session.scalar(
+                select(XlsxExtraction.id).where(XlsxExtraction.file_asset_id == claim.file_asset_id)
+            )
+        else:
+            existing_extraction_id = await session.scalar(
+                select(CsvExtraction.id).where(CsvExtraction.file_asset_id == claim.file_asset_id)
+            )
@@
-        extraction: PdfExtraction | DocxExtraction | XlsxExtraction
+        extraction: PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction
@@
-        else:
+        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
             if not isinstance(result, XlsxExtractionResult):
@@
                 if cell_batch:
                     await session.execute(insert(XlsxExtractionCell), cell_batch)
+        else:
+            if not isinstance(result, CsvExtractionResult):
+                raise TypeError("CSV extraction completion requires a CSV result.")
+            if result.row_count != len(result.rows):
+                raise ValueError("CSV extraction result row count is inconsistent.")
+            extraction = CsvExtraction(
+                file_asset_id=claim.file_asset_id,
+                processing_operation_id=claim.operation_id,
+                encoding=result.encoding,
+                delimiter=result.delimiter,
+                row_count=result.row_count,
+                column_count=result.column_count,
+            )
         if operation_type != ProcessingOperationType.XLSX_EXTRACTION:
             session.add(extraction)
             await session.flush()

+        if operation_type == ProcessingOperationType.CSV_EXTRACTION:
+            if not isinstance(result, CsvExtractionResult):
+                raise TypeError("CSV extraction completion requires a CSV result.")
+            row_batch: list[dict[str, object]] = []
+            for sequence_number, cells in enumerate(result.rows, start=1):
+                row_batch.append(
+                    {
+                        "id": uuid4(),
+                        "extraction_id": extraction.id,
+                        "sequence_number": sequence_number,
+                        "cells": list(cells),
+                    }
+                )
+                if len(row_batch) == _CSV_ROW_INSERT_BATCH_SIZE:
+                    await session.execute(insert(CsvExtractionRow), row_batch)
+                    row_batch.clear()
+            if row_batch:
+                await session.execute(insert(CsvExtractionRow), row_batch)
```

The common failure transition in `backend/app/services/processing_operation_failure.py` also fences on operation ID, asset ID, type, processing status, lease owner, lease generation, and unexpired database-clock lease. It only persists a bounded safe code/message; retryable failures schedule the existing exponential-backoff retry, permanent failures become `failed`, and integrity failures become `needs_attention`. Stale workers get `ProcessingFailureLeaseLostError` instead of overwriting newer state.

## Complete migration

`alembic/versions/e2a41d8c6b7f_add_csv_extraction.py`:

```python
"""add CSV extraction persistence

Revision ID: e2a41d8c6b7f
Revises: 4d91c73a8ef2
Create Date: 2026-12-09 14:56:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a41d8c6b7f"
down_revision: str | Sequence[str] | None = "4d91c73a8ef2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add durable CSV extraction results and the CSV processing operation type."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction')",
    )

    op.create_table(
        "csv_extractions",
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("encoding", sa.String(length=32), nullable=False),
        sa.Column("delimiter", sa.String(length=1), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("column_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "row_count >= 0",
            name=op.f("ck_csv_extractions_row_count_non_negative"),
        ),
        sa.CheckConstraint(
            "column_count >= 0",
            name=op.f("ck_csv_extractions_column_count_non_negative"),
        ),
        sa.CheckConstraint(
            "length(encoding) > 0",
            name=op.f("ck_csv_extractions_encoding_not_empty"),
        ),
        sa.CheckConstraint(
            "length(delimiter) = 1",
            name=op.f("ck_csv_extractions_delimiter_single_character"),
        ),
        sa.ForeignKeyConstraint(
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_csv_extractions_file_asset_id_file_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            name=op.f("fk_csv_extractions_processing_operation_id_processing_operations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_csv_extractions")),
        sa.UniqueConstraint("file_asset_id", name="uq_csv_extractions_file_asset_id"),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_csv_extractions_processing_operation_id",
        ),
    )
    op.create_table(
        "csv_extraction_rows",
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("cells", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "sequence_number > 0",
            name=op.f("ck_csv_extraction_rows_sequence_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["csv_extractions.id"],
            name=op.f("fk_csv_extraction_rows_extraction_id_csv_extractions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_csv_extraction_rows")),
        sa.UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_csv_extraction_rows_extraction_sequence",
        ),
    )


def downgrade() -> None:
    """Remove CSV extraction results and restore the processing operation constraint."""

    op.drop_table("csv_extraction_rows")
    op.drop_table("csv_extractions")
    op.execute("DELETE FROM processing_operations WHERE operation_type = 'csv_extraction'")
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation')",
    )
```

The migration adds metadata/rows with `ON DELETE CASCADE`, one extraction per file, one extraction per operation, and one row per `(extraction_id, sequence_number)`. No separate CSV activity table is introduced. Downgrade intentionally deletes CSV operations before restoring the old type check; only offline SQL generation was performed in this checkout.

## File activity integration

The Sprint 14 file-activity service (`backend/app/services/file_activity.py`) combines registration, generic processing operations, and XLSX-to-CSV transformation rows using one `UNION ALL` subquery, then applies the cursor predicate/order/page limit in the outer query. It explicitly excludes `XLSX_CSV_TRANSFORMATION` from the generic processing branch so a transformation appears exactly once via its linked transformation row. No CSV-specific branch is required: `CSV_EXTRACTION` flows through the generic processing branch as an ordinary durable operation, with its operation ID and status.

Ordering remains descending by source `created_at`, `source_type`, then source UUID; the cursor carries those same fields and uses strict less-than predicates for the descending order. The API's `require_file_asset_reader` dependency runs before the service query; inaccessible and missing file IDs share the existing concealed `404`.

CSV activity integration assertions are in the complete `tests/integration/test_file_activity_api_integration.py` in package 05. They seed a completed `csv_extraction` operation and assert it appears as exactly one `processing_operation` with `operation_type == "csv_extraction"` and its operation ID. The integration test suite did not execute due the recorded PostgreSQL connection refusal.

## Review conclusion for this appendix

Code inspection supports reuse of the durable worker lifecycle and atomic lease-fenced completion design. It does not substitute for database verification: the integration test for worker dispatch/persistence, stale lease rollback, activity behavior, constraints, or migration upgrade/downgrade remains to be run with PostgreSQL available.