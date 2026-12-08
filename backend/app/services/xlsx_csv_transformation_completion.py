import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction, XlsxExtractionWorksheet
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.xlsx_csv_transformer import XlsxCsvTransformationResult
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectAlreadyExistsError
from backend.app.storage.protocols import StorageBackend
from backend.app.storage.types import StoredObjectMetadata

logger = get_logger(__name__)


class XlsxCsvTransformationCompletionError(RuntimeError):
    """Base exception for worksheet transformation completion failures."""


class XlsxCsvTransformationLeaseLostError(XlsxCsvTransformationCompletionError):
    """Raised when the worker no longer owns the transformation lease."""


class XlsxCsvTransformationCompletionIntegrityError(XlsxCsvTransformationCompletionError):
    """Raised when output storage or transformation provenance is inconsistent."""


class XlsxCsvTransformationCompletionAssetNotAvailableError(XlsxCsvTransformationCompletionError):
    """Raised when the source asset is unavailable during completion."""


def _validate_stored_object(
    metadata: StoredObjectMetadata,
    *,
    storage_key: str,
    size_bytes: int,
    sha256: str,
) -> None:
    if (
        not isinstance(metadata, StoredObjectMetadata)
        or metadata.storage_key != storage_key
        or metadata.size_bytes != size_bytes
        or metadata.sha256 != sha256
    ):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Stored CSV metadata does not match the generated output."
        )


async def _verify_stored_csv(
    storage: StorageBackend,
    *,
    storage_key: str,
    size_bytes: int,
    sha256: str,
) -> None:
    metadata = await storage.inspect(storage_key)
    _validate_stored_object(
        metadata,
        storage_key=storage_key,
        size_bytes=size_bytes,
        sha256=sha256,
    )


def _output_filename(source_filename: str, worksheet_name: str) -> str:
    source_stem = Path(source_filename).stem or "workbook"
    safe_worksheet_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", worksheet_name).strip(" .")
    if not safe_worksheet_name:
        safe_worksheet_name = "worksheet"
    filename = f"{source_stem}-{safe_worksheet_name}.csv"
    if len(filename) > 255:
        filename = f"{filename[:251].rstrip(' .')}.csv"
    return filename


async def _compensate_unreferenced_object(
    session: AsyncSession,
    storage: StorageBackend,
    *,
    claim: ProcessingClaim,
    transformation_id: UUID,
    storage_backend: str,
    storage_key: str,
) -> None:
    try:
        async with session.begin():
            live_operation_id = await session.scalar(
                select(ProcessingOperation.id)
                .where(
                    ProcessingOperation.id == claim.operation_id,
                    ProcessingOperation.file_asset_id == claim.file_asset_id,
                    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                    ProcessingOperation.lease_generation == claim.lease_generation,
                    ProcessingOperation.lease_owner == claim.lease_owner,
                    ProcessingOperation.lease_expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            )
            if live_operation_id is None:
                return
            await session.scalar(
                select(XlsxCsvTransformation.id)
                .where(XlsxCsvTransformation.id == transformation_id)
                .with_for_update()
            )
            asset_id = await session.scalar(
                select(FileAsset.id).where(
                    FileAsset.storage_backend == storage_backend,
                    FileAsset.storage_key == storage_key,
                )
            )
            if asset_id is None:
                await storage.delete(storage_key)
    except Exception as error:
        logger.warning(
            "Unable to compensate an unreferenced XLSX CSV object",
            extra={
                "event": "xlsx_csv_transformation_storage_compensation_failed",
                "transformation_id": str(transformation_id),
                "storage_key": storage_key,
            },
            exc_info=(type(error), error, error.__traceback__),
        )


async def complete_xlsx_csv_transformation(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: XlsxCsvTransformationResult,
    *,
    settings: Settings,
) -> FileAsset:
    """Publish and atomically register a transformed CSV under the worker lease."""

    if session.in_transaction():
        raise RuntimeError(
            "XLSX CSV transformation completion requires ownership of the session transaction."
        )
    if not isinstance(result, XlsxCsvTransformationResult) or not isinstance(
        result.csv_bytes,
        bytes,
    ):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation output must contain serialized CSV bytes."
        )

    async with session.begin():
        context = await session.execute(
            select(XlsxCsvTransformation, FileAsset, XlsxExtractionWorksheet)
            .join(
                FileAsset,
                FileAsset.id == XlsxCsvTransformation.source_file_asset_id,
            )
            .join(
                XlsxExtractionWorksheet,
                XlsxExtractionWorksheet.id == XlsxCsvTransformation.worksheet_id,
            )
            .join(
                XlsxExtraction,
                XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id,
            )
            .where(
                XlsxCsvTransformation.id == result.transformation_id,
                XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
                XlsxExtraction.file_asset_id == claim.file_asset_id,
            )
        )
        row = context.one_or_none()
        if row is None:
            raise XlsxCsvTransformationCompletionIntegrityError(
                "The transformation request does not match the claimed source operation."
            )
        transformation, source_asset, worksheet = row
        if source_asset.status != FileAssetStatus.AVAILABLE:
            raise XlsxCsvTransformationCompletionAssetNotAvailableError(
                "The source file asset is unavailable during transformation completion."
            )
        source_project_id = source_asset.project_id
        source_filename = source_asset.original_filename
        storage_backend_name = source_asset.storage_backend
        worksheet_name = worksheet.name
        storage_key = str(transformation.id)

    csv_bytes = result.csv_bytes
    size_bytes = len(csv_bytes)
    sha256 = hashlib.sha256(csv_bytes).hexdigest()
    storage = create_storage_backend_for(storage_backend_name, settings)
    object_published_here = False

    try:
        if await storage.exists(storage_key):
            await _verify_stored_csv(
                storage,
                storage_key=storage_key,
                size_bytes=size_bytes,
                sha256=sha256,
            )
        else:
            with TemporaryDirectory(prefix="forgestruct-xlsx-csv-") as temporary_directory:
                source = Path(temporary_directory) / "worksheet.csv"
                source.write_bytes(csv_bytes)
                try:
                    await storage.store(source, storage_key)
                except StorageObjectAlreadyExistsError:
                    await _verify_stored_csv(
                        storage,
                        storage_key=storage_key,
                        size_bytes=size_bytes,
                        sha256=sha256,
                    )
                else:
                    object_published_here = True
                    await _verify_stored_csv(
                        storage,
                        storage_key=storage_key,
                        size_bytes=size_bytes,
                        sha256=sha256,
                    )

        async with session.begin():
            operation_update = (
                update(ProcessingOperation)
                .where(
                    ProcessingOperation.id == claim.operation_id,
                    ProcessingOperation.file_asset_id == claim.file_asset_id,
                    ProcessingOperation.operation_type
                    == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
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
            completed_operation_id = (await session.execute(operation_update)).scalar_one_or_none()

            if completed_operation_id is None:
                completed = await session.execute(
                    select(ProcessingOperation, XlsxCsvTransformation, FileAsset)
                    .join(
                        XlsxCsvTransformation,
                        XlsxCsvTransformation.processing_operation_id == ProcessingOperation.id,
                    )
                    .join(
                        FileAsset,
                        FileAsset.id == XlsxCsvTransformation.output_file_asset_id,
                    )
                    .where(
                        ProcessingOperation.id == claim.operation_id,
                        ProcessingOperation.file_asset_id == claim.file_asset_id,
                        ProcessingOperation.operation_type
                        == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
                        ProcessingOperation.status == ProcessingOperationStatus.COMPLETED,
                        XlsxCsvTransformation.id == result.transformation_id,
                    )
                )
                completed_row = completed.one_or_none()
                if completed_row is None:
                    raise XlsxCsvTransformationLeaseLostError(
                        "Transformation lease is expired or no longer owned by this worker."
                    )
                _, completed_transformation, output_asset = completed_row
                _validate_completed_asset(
                    completed_transformation,
                    output_asset,
                    project_id=source_project_id,
                    storage_backend=storage_backend_name,
                    storage_key=storage_key,
                    size_bytes=size_bytes,
                    sha256=sha256,
                )
                return output_asset

            locked_transformation = await session.scalar(
                select(XlsxCsvTransformation)
                .where(
                    XlsxCsvTransformation.id == result.transformation_id,
                    XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                    XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
                )
                .with_for_update()
            )
            locked_source_asset = await session.scalar(
                select(FileAsset).where(FileAsset.id == claim.file_asset_id).with_for_update()
            )
            if locked_transformation is None or locked_source_asset is None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "Transformation provenance disappeared before completion."
                )
            if locked_source_asset.status != FileAssetStatus.AVAILABLE:
                raise XlsxCsvTransformationCompletionAssetNotAvailableError(
                    "The source file asset is unavailable during transformation completion."
                )
            if locked_source_asset.project_id != source_project_id:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The source project changed during transformation completion."
                )

            locked_worksheet = await session.scalar(
                select(XlsxExtractionWorksheet)
                .join(
                    XlsxExtraction,
                    XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id,
                )
                .where(
                    XlsxExtractionWorksheet.id == locked_transformation.worksheet_id,
                    XlsxExtraction.file_asset_id == claim.file_asset_id,
                )
            )
            if locked_worksheet is None or locked_worksheet.name != worksheet_name:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The selected worksheet no longer belongs to the source extraction."
                )
            if locked_transformation.output_file_asset_id is not None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The transformation already references an output asset before completion."
                )

            existing_asset_id = await session.scalar(
                select(FileAsset.id).where(
                    FileAsset.storage_backend == storage_backend_name,
                    FileAsset.storage_key == storage_key,
                )
            )
            if existing_asset_id is not None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The transformation storage key is already registered to another file asset."
                )

            asset = FileAsset(
                id=uuid4(),
                project_id=locked_source_asset.project_id,
                original_filename=_output_filename(source_filename, locked_worksheet.name),
                original_extension=".csv",
                declared_media_type="text/csv",
                size_bytes=size_bytes,
                sha256=sha256,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
                status=FileAssetStatus.AVAILABLE,
            )
            session.add(asset)
            await session.flush()
            locked_transformation.output_file_asset_id = asset.id
            await session.flush()

            return asset
    except XlsxCsvTransformationLeaseLostError:
        raise
    except Exception:
        if object_published_here:
            await _compensate_unreferenced_object(
                session,
                storage,
                claim=claim,
                transformation_id=result.transformation_id,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
            )
        raise


def _validate_completed_asset(
    transformation: XlsxCsvTransformation,
    asset: FileAsset,
    *,
    project_id: UUID,
    storage_backend: str,
    storage_key: str,
    size_bytes: int,
    sha256: str,
) -> None:
    expected_values = {
        "project_id": project_id,
        "original_extension": ".csv",
        "declared_media_type": "text/csv",
        "size_bytes": size_bytes,
        "sha256": sha256,
        "storage_backend": storage_backend,
        "storage_key": storage_key,
        "status": FileAssetStatus.AVAILABLE,
    }
    if transformation.output_file_asset_id != asset.id:
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Completed transformation references an inconsistent output asset."
        )
    for field, expected in expected_values.items():
        if getattr(asset, field) != expected:
            raise XlsxCsvTransformationCompletionIntegrityError(
                f"Completed transformation output has inconsistent {field}."
            )
