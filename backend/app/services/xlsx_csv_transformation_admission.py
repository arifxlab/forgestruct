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
from backend.app.services.csv_json_transformer import CSV_TO_JSON_TRANSFORMATION_ID
from backend.app.services.json_csv_transformer import JSON_TO_CSV_TRANSFORMATION_ID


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


class TransformationSourceFormatError(XlsxCsvTransformationAdmissionError):
    """Raised when the uploaded asset does not match the requested transformation source."""


class XlsxExtractionNotCompletedError(XlsxCsvTransformationAdmissionError):
    """Raised when no completed XLSX extraction exists for the source asset."""


class XlsxWorksheetNotFoundError(XlsxCsvTransformationAdmissionError):
    """Raised when the worksheet does not belong to the source extraction."""


async def _existing_transformation(
    session: AsyncSession,
    *,
    project_id: UUID,
    source_file_asset_id: UUID,
    worksheet_id: UUID | None,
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
                transformation_identifier="xlsx-to-csv",
                transformation_options=None,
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


async def _admit_file_transformation(
    session: AsyncSession,
    *,
    source_file_asset_id: UUID,
    idempotency_key: str,
    options: dict[str, object],
    transformation_identifier: str,
    source_extension: str,
) -> XlsxCsvTransformation:
    """Persist an idempotent file transformation on the existing durable worker path."""

    if session.in_transaction():
        raise RuntimeError("CSV JSON transformation admission requires an idle session.")
    if not isinstance(idempotency_key, str):
        raise InvalidTransformationIdempotencyKeyError("Idempotency key must be a string.")
    normalized_key = idempotency_key.strip()
    if not normalized_key or len(normalized_key) > 128:
        raise InvalidTransformationIdempotencyKeyError(
            "Idempotency key must contain 1 to 128 characters."
        )
    if not isinstance(source_file_asset_id, UUID):
        raise XlsxCsvTransformationAdmissionError("Source file asset identifier must be a UUID.")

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
                worksheet_id=None,
                idempotency_key=normalized_key,
            )
            if existing is not None:
                if (
                    existing.transformation_identifier != transformation_identifier
                    or existing.transformation_options != options
                ):
                    raise TransformationIdempotencyConflictError(
                        "The idempotency key was already used for a different transformation."
                    )
                return existing

            if source_asset.status != FileAssetStatus.AVAILABLE:
                raise TransformationSourceNotAvailableError(
                    f"File asset '{source_file_asset_id}' is not available for transformation."
                )
            if (
                source_asset.original_extension is None
                or source_asset.original_extension.casefold().lstrip(".") != source_extension
            ):
                raise TransformationSourceFormatError(
                    f"Only {source_extension.upper()} source files can be transformed."
                )
            if source_asset.storage_backend is None or source_asset.storage_key is None:
                raise TransformationSourceNotAvailableError(
                    f"File asset '{source_file_asset_id}' has no stored source content."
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
                worksheet_id=None,
                processing_operation_id=operation.id,
                idempotency_key=normalized_key,
                transformation_identifier=transformation_identifier,
                transformation_options=dict(options),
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
                XlsxCsvTransformation.idempotency_key == normalized_key,
            )
        )
        if existing is None:
            raise
        if (
            existing.source_file_asset_id != source_file_asset_id
            or existing.worksheet_id is not None
            or existing.transformation_identifier != transformation_identifier
            or existing.transformation_options != options
        ):
            raise TransformationIdempotencyConflictError(
                "The idempotency key was already used for a different transformation."
            ) from None
        return existing


async def admit_csv_json_transformation(
    session: AsyncSession,
    *,
    source_file_asset_id: UUID,
    idempotency_key: str,
    options: dict[str, object],
) -> XlsxCsvTransformation:
    """Persist an idempotent CSV-to-JSON transformation request."""

    encoding = options.get("encoding")
    delimiter = options.get("delimiter")
    has_header = options.get("has_header")
    if (
        encoding not in {"utf-8", "utf-8-sig"}
        or not isinstance(delimiter, str)
        or len(delimiter) != 1
        or delimiter in {'"', "\r", "\n", "\x00"}
        or not isinstance(has_header, bool)
    ):
        raise XlsxCsvTransformationAdmissionError("CSV transformation options are invalid.")
    return await _admit_file_transformation(
        session,
        source_file_asset_id=source_file_asset_id,
        idempotency_key=idempotency_key,
        options=options,
        transformation_identifier=CSV_TO_JSON_TRANSFORMATION_ID,
        source_extension="csv",
    )


async def admit_json_csv_transformation(
    session: AsyncSession,
    *,
    source_file_asset_id: UUID,
    idempotency_key: str,
    options: dict[str, object],
) -> XlsxCsvTransformation:
    """Persist an idempotent JSON-to-CSV transformation request."""

    encoding = options.get("encoding")
    delimiter = options.get("delimiter")
    include_header = options.get("include_header")
    if (
        encoding not in {"utf-8", "utf-8-sig"}
        or not isinstance(delimiter, str)
        or len(delimiter) != 1
        or delimiter in {'"', "\r", "\n", "\x00"}
        or not isinstance(include_header, bool)
    ):
        raise XlsxCsvTransformationAdmissionError("JSON transformation options are invalid.")
    return await _admit_file_transformation(
        session,
        source_file_asset_id=source_file_asset_id,
        idempotency_key=idempotency_key,
        options=options,
        transformation_identifier=JSON_TO_CSV_TRANSFORMATION_ID,
        source_extension="json",
    )
