from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionWorksheet,
)


class XlsxCsvTransformationAdmissionError(Exception):
    """Base exception for worksheet transformation admission failures."""


class InvalidTransformationIdempotencyKeyError(XlsxCsvTransformationAdmissionError):
    """Raised when a transformation idempotency key is invalid."""


class TransformationIdempotencyConflictError(XlsxCsvTransformationAdmissionError):
    """Raised when an idempotency key is reused for another request."""


class TransformationSourceNotFoundError(XlsxCsvTransformationAdmissionError):
    """Raised when the requested source file asset does not exist."""


class TransformationSourceNotAvailableError(XlsxCsvTransformationAdmissionError):
    """Raised when the requested source file asset is unavailable."""


class XlsxExtractionNotCompletedError(XlsxCsvTransformationAdmissionError):
    """Raised when no completed XLSX extraction exists for the source asset."""


class XlsxWorksheetNotFoundError(XlsxCsvTransformationAdmissionError):
    """Raised when the worksheet does not belong to the source extraction."""


async def _existing_transformation(
    session: AsyncSession,
    *,
    project_id: UUID,
    source_file_asset_id: UUID,
    worksheet_id: UUID,
    idempotency_key: str,
) -> XlsxCsvTransformation | None:
    transformation = await session.scalar(
        select(XlsxCsvTransformation).where(
            XlsxCsvTransformation.project_id == project_id,
            XlsxCsvTransformation.idempotency_key == idempotency_key,
        )
    )
    if transformation is None:
        return None

    if (
        transformation.source_file_asset_id != source_file_asset_id
        or transformation.worksheet_id != worksheet_id
    ):
        raise TransformationIdempotencyConflictError(
            "The idempotency key was already used for a different worksheet transformation."
        )

    return transformation


async def admit_xlsx_csv_transformation(
    session: AsyncSession,
    *,
    source_file_asset_id: UUID,
    worksheet_id: UUID,
    idempotency_key: str,
) -> XlsxCsvTransformation:
    """Persist an idempotent worksheet transformation and its worker operation."""

    if session.in_transaction():
        raise RuntimeError(
            "XLSX CSV transformation admission requires a session without an active transaction."
        )

    if not isinstance(idempotency_key, str):
        raise InvalidTransformationIdempotencyKeyError("Idempotency key must be a string.")

    normalized_idempotency_key = idempotency_key.strip()
    if not normalized_idempotency_key or len(normalized_idempotency_key) > 128:
        raise InvalidTransformationIdempotencyKeyError(
            "Idempotency key must contain 1 to 128 characters."
        )

    if not isinstance(source_file_asset_id, UUID) or not isinstance(worksheet_id, UUID):
        raise XlsxCsvTransformationAdmissionError(
            "Source file asset and worksheet identifiers must be UUIDs."
        )

    source_project_id: UUID | None = None
    try:
        async with session.begin():
            source_asset = await session.scalar(
                select(FileAsset).where(FileAsset.id == source_file_asset_id).with_for_update()
            )
            if source_asset is None:
                raise TransformationSourceNotFoundError(
                    f"File asset '{source_file_asset_id}' does not exist."
                )

            source_project_id = source_asset.project_id
            existing = await _existing_transformation(
                session,
                project_id=source_project_id,
                source_file_asset_id=source_file_asset_id,
                worksheet_id=worksheet_id,
                idempotency_key=normalized_idempotency_key,
            )
            if existing is not None:
                return existing

            if source_asset.status != FileAssetStatus.AVAILABLE:
                raise TransformationSourceNotAvailableError(
                    f"File asset '{source_file_asset_id}' is not available for transformation."
                )

            extraction = await session.scalar(
                select(XlsxExtraction).where(XlsxExtraction.file_asset_id == source_file_asset_id)
            )
            if extraction is None:
                raise XlsxExtractionNotCompletedError(
                    f"File asset '{source_file_asset_id}' has no completed XLSX extraction."
                )

            completed_operation_id = await session.scalar(
                select(ProcessingOperation.id).where(
                    ProcessingOperation.file_asset_id == source_file_asset_id,
                    ProcessingOperation.operation_type == ProcessingOperationType.XLSX_EXTRACTION,
                    ProcessingOperation.status == ProcessingOperationStatus.COMPLETED,
                )
            )
            if completed_operation_id is None:
                raise XlsxExtractionNotCompletedError(
                    f"File asset '{source_file_asset_id}' has no completed XLSX extraction."
                )

            worksheet = await session.scalar(
                select(XlsxExtractionWorksheet).where(
                    XlsxExtractionWorksheet.id == worksheet_id,
                    XlsxExtractionWorksheet.extraction_id == extraction.id,
                )
            )
            if worksheet is None:
                raise XlsxWorksheetNotFoundError(
                    f"Worksheet '{worksheet_id}' does not belong to source file asset "
                    f"'{source_file_asset_id}'."
                )

            transformation_id = uuid4()
            operation = ProcessingOperation(
                id=uuid4(),
                file_asset_id=source_file_asset_id,
                operation_type=ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
                operation_key=str(transformation_id),
                status=ProcessingOperationStatus.PENDING,
            )
            transformation = XlsxCsvTransformation(
                id=transformation_id,
                project_id=source_project_id,
                source_file_asset_id=source_file_asset_id,
                worksheet_id=worksheet_id,
                processing_operation_id=operation.id,
                idempotency_key=normalized_idempotency_key,
                processing_operation=operation,
            )
            session.add_all([operation, transformation])
            await session.flush()
            session.add(
                StorageWriteIntent(
                    backend=source_asset.storage_backend,
                    object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    object_key=str(transformation_id),
                    transformation_id=transformation_id,
                )
            )

        return transformation
    except IntegrityError:
        if source_project_id is None:
            raise

        existing = await session.scalar(
            select(XlsxCsvTransformation).where(
                XlsxCsvTransformation.project_id == source_project_id,
                XlsxCsvTransformation.idempotency_key == normalized_idempotency_key,
            )
        )
        if existing is None:
            raise

        if (
            existing.source_file_asset_id != source_file_asset_id
            or existing.worksheet_id != worksheet_id
        ):
            raise TransformationIdempotencyConflictError(
                "The idempotency key was already used for a different worksheet transformation."
            ) from None

        return existing
