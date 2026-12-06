"""Atomic persistence and completion of PDF processing operations."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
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
    """Raised when the file asset already has a persisted PDF extraction."""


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
    result: PdfExtractionResult,
) -> PdfExtraction:
    """Atomically complete a claimed operation and persist its PDF extraction.

    This service owns its database transaction. The caller must provide a
    session without an already active transaction.
    """

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )

    async with session.begin():
        statement = (
            update(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id == claim.file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.PDF_EXTRACTION,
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

        existing_extraction_id = await session.scalar(
            select(PdfExtraction.id).where(PdfExtraction.file_asset_id == claim.file_asset_id)
        )
        if existing_extraction_id is not None:
            raise ProcessingCompletionAlreadyExistsError(
                f"File asset '{claim.file_asset_id}' already has a PDF extraction."
            )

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

        session.add(extraction)
        await session.flush()

    return extraction
