"""Atomic persistence and completion of durable extraction operations."""

from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.csv_extraction import CsvExtractionResult
from backend.app.services.docx_extraction import DocxExtractionResult
from backend.app.services.extraction_contract import EXTRACTOR_VERSIONS, ExtractionProvenance
from backend.app.services.pdf_extraction import PdfExtractionResult
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.txt_extraction import TxtExtractionResult
from backend.app.services.xlsx_extraction import XlsxExtractionResult

_XLSX_CELL_INSERT_BATCH_SIZE = 500
_CSV_ROW_INSERT_BATCH_SIZE = 250
_TXT_LINE_INSERT_BATCH_SIZE = 500


class ProcessingCompletionError(RuntimeError):
    """Base exception for processing completion failures."""


class ProcessingCompletionTransactionError(ProcessingCompletionError):
    """Raised when the completion service does not own the transaction."""


class ProcessingCompletionLeaseLostError(ProcessingCompletionError):
    """Raised when a worker no longer owns a valid processing lease."""


class ProcessingCompletionAssetNotFoundError(ProcessingCompletionError):
    """Raised when the target file asset does not exist."""


class ProcessingCompletionAssetNotAvailableError(ProcessingCompletionError):
    """Raised when the target file asset is not available for extraction."""


class ProcessingCompletionAlreadyExistsError(ProcessingCompletionError):
    """Raised when the file asset already has a persisted extraction result."""


def _validate_asset(asset: FileAsset | None, file_asset_id: UUID) -> FileAsset:
    if asset is None:
        raise ProcessingCompletionAssetNotFoundError(
            f"File asset '{file_asset_id}' does not exist."
        )

    if asset.status != FileAssetStatus.AVAILABLE:
        raise ProcessingCompletionAssetNotAvailableError(
            f"File asset '{file_asset_id}' is not available for extraction."
        )

    return asset


async def complete_processing_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: (
        PdfExtractionResult
        | DocxExtractionResult
        | XlsxExtractionResult
        | CsvExtractionResult
        | TxtExtractionResult
    ),
) -> PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction | TxtExtraction:
    """Atomically complete a claimed operation and persist its format-specific result.

    This service owns its database transaction. The caller must provide a
    session without an already active transaction.
    """

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )

    operation_type = ProcessingOperationType(claim.operation_type)
    if operation_type not in {
        ProcessingOperationType.PDF_EXTRACTION,
        ProcessingOperationType.DOCX_EXTRACTION,
        ProcessingOperationType.XLSX_EXTRACTION,
        ProcessingOperationType.CSV_EXTRACTION,
        ProcessingOperationType.TXT_EXTRACTION,
    }:
        raise ValueError("The processing completion service does not support this operation type.")

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == claim.file_asset_id).with_for_update()
        )
        asset = _validate_asset(asset, claim.file_asset_id)
        if asset.sha256 is None:
            raise ProcessingCompletionAssetNotAvailableError(
                "The available file asset has no source checksum."
            )
        provenance = ExtractionProvenance(
            file_asset_id=asset.id,
            processing_operation_id=claim.operation_id,
            source_sha256=asset.sha256,
            extractor_version=EXTRACTOR_VERSIONS[operation_type],
        )

        statement = (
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
        )

        completed_operation_id = (await session.execute(statement)).scalar_one_or_none()
        if completed_operation_id is None:
            raise ProcessingCompletionLeaseLostError(
                "Processing lease is expired or no longer owned by this worker."
            )

        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(PdfExtraction.id).where(PdfExtraction.file_asset_id == claim.file_asset_id)
            )
        elif operation_type == ProcessingOperationType.DOCX_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(DocxExtraction.id).where(DocxExtraction.file_asset_id == claim.file_asset_id)
            )
        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(XlsxExtraction.id).where(XlsxExtraction.file_asset_id == claim.file_asset_id)
            )
        elif operation_type == ProcessingOperationType.CSV_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(CsvExtraction.id).where(CsvExtraction.file_asset_id == claim.file_asset_id)
            )
        else:
            existing_extraction_id = await session.scalar(
                select(TxtExtraction.id).where(TxtExtraction.file_asset_id == claim.file_asset_id)
            )
        if existing_extraction_id is not None:
            raise ProcessingCompletionAlreadyExistsError(
                f"File asset '{claim.file_asset_id}' already has an extraction for this operation."
            )

        extraction: PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction | TxtExtraction
        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
            if not isinstance(result, PdfExtractionResult):
                raise TypeError("PDF extraction completion requires a PDF result.")
            extraction = PdfExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=result.metadata.title,
                author=result.metadata.author,
                subject=result.metadata.subject,
                creator=result.metadata.creator,
                producer=result.metadata.producer,
                page_count=result.page_count,
                pages=[
                    PdfExtractionPage(
                        page_number=page.page_number,
                        text=page.text,
                    )
                    for page in result.pages
                ],
            )
        elif operation_type == ProcessingOperationType.DOCX_EXTRACTION:
            if not isinstance(result, DocxExtractionResult):
                raise TypeError("DOCX extraction completion requires a DOCX result.")
            properties = result.properties
            extraction = DocxExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=properties.title,
                subject=properties.subject,
                author=properties.author,
                keywords=properties.keywords,
                comments=properties.comments,
                category=properties.category,
                content_status=properties.content_status,
                identifier=properties.identifier,
                language=properties.language,
                last_modified_by=properties.last_modified_by,
                last_printed=properties.last_printed,
                document_created_at=properties.created,
                document_modified_at=properties.modified,
                revision=properties.revision,
                version=properties.version,
                blocks=[
                    DocxExtractionBlock(
                        sequence_number=block.sequence_number,
                        block_type=block.block_type,
                        style=block.style,
                        text=block.text,
                        table_data=(
                            [list(row) for row in block.table_data]
                            if block.table_data is not None
                            else None
                        ),
                    )
                    for block in result.blocks
                ],
            )
        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
            if not isinstance(result, XlsxExtractionResult):
                raise TypeError("XLSX extraction completion requires an XLSX result.")
            metadata = result.metadata
            extraction = XlsxExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=metadata.title,
                creator=metadata.creator,
                workbook_created_at=metadata.created,
                workbook_modified_at=metadata.modified,
                date_system=metadata.date_system,
            )
            session.add(extraction)
            await session.flush()

            worksheet_rows: list[XlsxExtractionWorksheet] = []
            for worksheet in result.worksheets:
                worksheet_rows.append(
                    XlsxExtractionWorksheet(
                        extraction_id=extraction.id,
                        ordinal=worksheet.ordinal,
                        name=worksheet.name,
                        visibility=worksheet.visibility,
                        min_row=worksheet.min_row,
                        max_row=worksheet.max_row,
                        min_column=worksheet.min_column,
                        max_column=worksheet.max_column,
                    )
                )
            session.add_all(worksheet_rows)
            await session.flush()

            for worksheet_result, worksheet_row in zip(
                result.worksheets,
                worksheet_rows,
                strict=True,
            ):
                cell_batch: list[dict[str, object]] = []
                for cell in worksheet_result.cells:
                    cell_batch.append(
                        {
                            "id": uuid4(),
                            "worksheet_id": worksheet_row.id,
                            "row_index": cell.row_index,
                            "column_index": cell.column_index,
                            "coordinate": cell.coordinate,
                            "value_type": cell.value_type,
                            "value": cell.value,
                            "formula": cell.formula,
                            "cached_value_type": cell.cached_value_type,
                            "cached_value": cell.cached_value,
                        }
                    )
                    if len(cell_batch) == _XLSX_CELL_INSERT_BATCH_SIZE:
                        await session.execute(insert(XlsxExtractionCell), cell_batch)
                        cell_batch.clear()
                if cell_batch:
                    await session.execute(insert(XlsxExtractionCell), cell_batch)
        elif operation_type == ProcessingOperationType.CSV_EXTRACTION:
            if not isinstance(result, CsvExtractionResult):
                raise TypeError("CSV extraction completion requires a CSV result.")
            if result.row_count != len(result.rows):
                raise ValueError("CSV extraction result row count is inconsistent.")
            extraction = CsvExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=claim.operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                encoding=result.encoding,
                delimiter=result.delimiter,
                row_count=result.row_count,
                column_count=result.column_count,
            )
        else:
            if not isinstance(result, TxtExtractionResult):
                raise TypeError("Text extraction completion requires a text result.")
            if result.line_count != len(result.lines):
                raise ValueError("Text extraction result line count is inconsistent.")
            extraction = TxtExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=claim.operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                encoding=result.encoding,
                line_count=result.line_count,
                character_count=result.character_count,
            )
        if operation_type != ProcessingOperationType.XLSX_EXTRACTION:
            session.add(extraction)
            await session.flush()

        if operation_type == ProcessingOperationType.CSV_EXTRACTION:
            if not isinstance(result, CsvExtractionResult):
                raise TypeError("CSV extraction completion requires a CSV result.")
            row_batch: list[dict[str, object]] = []
            for sequence_number, cells in enumerate(result.rows, start=1):
                row_batch.append(
                    {
                        "id": uuid4(),
                        "extraction_id": extraction.id,
                        "sequence_number": sequence_number,
                        "cells": list(cells),
                    }
                )
                if len(row_batch) == _CSV_ROW_INSERT_BATCH_SIZE:
                    await session.execute(insert(CsvExtractionRow), row_batch)
                    row_batch.clear()
            if row_batch:
                await session.execute(insert(CsvExtractionRow), row_batch)
        elif operation_type == ProcessingOperationType.TXT_EXTRACTION:
            if not isinstance(result, TxtExtractionResult):
                raise TypeError("Text extraction completion requires a text result.")
            line_batch: list[dict[str, object]] = []
            for sequence_number, line in enumerate(result.lines, start=1):
                line_batch.append(
                    {
                        "id": uuid4(),
                        "extraction_id": extraction.id,
                        "sequence_number": sequence_number,
                        "text": line,
                    }
                )
                if len(line_batch) == _TXT_LINE_INSERT_BATCH_SIZE:
                    await session.execute(insert(TxtExtractionLine), line_batch)
                    line_batch.clear()
            if line_batch:
                await session.execute(insert(TxtExtractionLine), line_batch)

    return extraction
