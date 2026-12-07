from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.docx_extraction import DocxExtraction
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation


class ProcessingOperationAdmissionError(Exception):
    """Base exception for processing operation admission failures."""


class ProcessingAssetNotFoundError(ProcessingOperationAdmissionError):
    """Raised when the requested file asset does not exist."""


class ProcessingAssetNotAvailableError(ProcessingOperationAdmissionError):
    """Raised when the requested file asset is not available."""


class PdfExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when a PDF extraction result already exists."""


class DocxExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when a DOCX extraction result already exists."""


class ProcessingOperationAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when an operation of the requested type already exists."""


async def admit_pdf_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist a durable PDF extraction operation for an available file asset.

    The service owns its database transaction. The caller must provide a
    session without an already active transaction.
    The file asset row lock serializes concurrent admissions for the same
    asset. The database unique constraint remains the final integrity guard.
    """

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )

        existing_extraction = await session.scalar(
            select(PdfExtraction.id).where(PdfExtraction.file_asset_id == file_asset_id)
        )

        if existing_extraction is not None:
            raise PdfExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a PDF extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.PDF_EXTRACTION,
            )
        )

        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a PDF extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.PDF_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation


async def admit_docx_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist a durable DOCX extraction operation for an available asset."""

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )

        existing_extraction = await session.scalar(
            select(DocxExtraction.id).where(DocxExtraction.file_asset_id == file_asset_id)
        )
        if existing_extraction is not None:
            raise DocxExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a DOCX extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.DOCX_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a DOCX extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.DOCX_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation
