from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation


class CsvExtractionAdmissionError(Exception):
    """Base exception for CSV extraction admission failures."""


class CsvAssetNotFoundError(CsvExtractionAdmissionError):
    """Raised when the requested file asset does not exist."""


class CsvAssetNotAvailableError(CsvExtractionAdmissionError):
    """Raised when the requested file asset is not available."""


class CsvExtractionAlreadyExistsError(CsvExtractionAdmissionError):
    """Raised when a CSV extraction operation or result already exists."""


async def admit_csv_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist one CSV extraction operation for an available file asset."""

    if session.in_transaction():
        raise RuntimeError(
            "CSV extraction admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )
        if asset is None:
            raise CsvAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")
        if asset.status != FileAssetStatus.AVAILABLE:
            raise CsvAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.CSV_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise CsvExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a CSV extraction."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.CSV_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation
