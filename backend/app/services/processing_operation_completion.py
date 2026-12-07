"""Atomic persistence and completion of durable extraction operations."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.services.docx_extraction import DocxExtractionResult
from backend.app.services.pdf_extraction import PdfExtractionResult
from backend.app.services.processing_claim import ProcessingClaim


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
    result: PdfExtractionResult | DocxExtractionResult,
) -> PdfExtraction | DocxExtraction:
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
    }:
        raise ValueError("The processing completion service does not support this operation type.")

    async with session.begin():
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

        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == claim.file_asset_id).with_for_update()
        )
        _validate_asset(asset, claim.file_asset_id)

        extraction_model = (
            PdfExtraction
            if operation_type == ProcessingOperationType.PDF_EXTRACTION
            else DocxExtraction
        )
        existing_extraction_id = await session.scalar(
            select(extraction_model.id).where(extraction_model.file_asset_id == claim.file_asset_id)
        )
        if existing_extraction_id is not None:
            raise ProcessingCompletionAlreadyExistsError(
                f"File asset '{claim.file_asset_id}' already has an extraction for this operation."
            )

        extraction: PdfExtraction | DocxExtraction
        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
            if not isinstance(result, PdfExtractionResult):
                raise TypeError("PDF extraction completion requires a PDF result.")
            extraction = PdfExtraction(
                file_asset_id=claim.file_asset_id,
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
        else:
            if not isinstance(result, DocxExtractionResult):
                raise TypeError("DOCX extraction completion requires a DOCX result.")
            properties = result.properties
            extraction = DocxExtraction(
                file_asset_id=claim.file_asset_id,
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

        session.add(extraction)
        await session.flush()

    return extraction
