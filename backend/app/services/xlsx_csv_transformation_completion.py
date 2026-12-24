import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction, XlsxExtractionWorksheet
from backend.app.services.csv_json_transformer import (
    CSV_TO_JSON_TRANSFORMATION_ID,
    CsvJsonTransformationResult,
)
from backend.app.services.json_csv_transformer import (
    JSON_TO_CSV_TRANSFORMATION_ID,
    JsonCsvTransformationResult,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.registered_transformation import RegisteredTransformationResult
from backend.app.services.storage_write_intents import (
    attach_transformation_output_intent,
    begin_transformation_storage_write,
    mark_transformation_storage_published,
)
from backend.app.services.transformation_engine import TransformationExecutionResult
from backend.app.services.xlsx_csv_transformer import (
    XLSX_CSV_TRANSFORMATION_REGISTRY,
    XlsxCsvTransformationResult,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.types import StoredObjectMetadata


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


def _output_filename(source_filename: str, worksheet_name: str) -> str:
    source_stem = Path(source_filename).stem or "workbook"
    safe_worksheet_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", worksheet_name).strip(" .")
    if not safe_worksheet_name:
        safe_worksheet_name = "worksheet"
    filename = f"{source_stem}-{safe_worksheet_name}.csv"
    if len(filename) > 255:
        filename = f"{filename[:251].rstrip(' .')}.csv"
    return filename


def _transformation_output_filename(
    source_filename: str,
    output_extension: str,
    *,
    worksheet_name: str | None,
) -> str:
    if worksheet_name is not None:
        return _output_filename(source_filename, worksheet_name)
    source_stem = (
        re.sub(
            r'[<>:"/\\|?*\x00-\x1f]',
            "_",
            Path(source_filename).stem,
        ).strip(" .")
        or "file"
    )
    filename = f"{source_stem}{output_extension}"
    if len(filename) > 255:
        filename = f"{filename[: 255 - len(output_extension)]}{output_extension}"
    return filename


def _validate_transformation_output(
    result: (
        XlsxCsvTransformationResult
        | CsvJsonTransformationResult
        | JsonCsvTransformationResult
        | RegisteredTransformationResult
    ),
) -> tuple[str, str]:
    if isinstance(result, RegisteredTransformationResult):
        registered_output = result.transformation_output
        content = registered_output.content
        capability = next(
            (
                item
                for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
                if item.identifier == registered_output.transformation_id
            ),
            None,
        )
        if capability is None:
            raise XlsxCsvTransformationCompletionIntegrityError(
                "Transformation output does not match a registered capability."
            )
        expected = (
            capability.identifier,
            capability.source_format.value,
            capability.target_format.value,
            capability.output_extension,
            capability.output_media_type,
        )
    elif isinstance(result, CsvJsonTransformationResult):
        content = result.json_bytes
        expected = (CSV_TO_JSON_TRANSFORMATION_ID, "csv", "json", ".json", "application/json")
    else:
        content = result.csv_bytes
        if isinstance(result, XlsxCsvTransformationResult):
            expected = ("xlsx-to-csv", "xlsx", "csv", ".csv", "text/csv")
        else:
            expected = (JSON_TO_CSV_TRANSFORMATION_ID, "json", "csv", ".csv", "text/csv")
    if not isinstance(content, bytes):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation output must contain serialized bytes."
        )
    transformation_output = result.transformation_output
    if not isinstance(result, XlsxCsvTransformationResult) and transformation_output is None:
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation output is missing registry metadata."
        )
    transformation_id, source_format, target_format, output_extension, output_media_type = expected
    if transformation_output is not None and (
        transformation_output.transformation_id != transformation_id
        or transformation_output.source_format.value != source_format
        or transformation_output.target_format.value != target_format
        or transformation_output.content != content
        or transformation_output.output_extension != output_extension
        or transformation_output.output_media_type != output_media_type
        or transformation_output.size_bytes != len(content)
        or transformation_output.sha256 != hashlib.sha256(content).hexdigest()
    ):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation output metadata does not match the generated content."
        )
    return output_extension, output_media_type


def _validate_output_provenance(
    transformation_output: TransformationExecutionResult | None,
    *,
    source_file_asset_id: UUID,
    source_worksheet_id: UUID | None,
    source_sha256: str | None = None,
) -> None:
    if transformation_output is not None and (
        transformation_output.provenance.get("source_file_asset_id") != str(source_file_asset_id)
        or (
            source_worksheet_id is not None
            and transformation_output.provenance.get("source_worksheet_id")
            != str(source_worksheet_id)
        )
        or (
            source_worksheet_id is None
            and "source_worksheet_id" in transformation_output.provenance
        )
        or (
            source_sha256 is not None
            and transformation_output.provenance.get("source_sha256") != source_sha256
        )
    ):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation provenance does not match its source asset."
        )


async def complete_xlsx_csv_transformation(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: (
        XlsxCsvTransformationResult
        | CsvJsonTransformationResult
        | JsonCsvTransformationResult
        | RegisteredTransformationResult
    ),
    *,
    settings: Settings,
) -> FileAsset:
    """Publish a transformation result under the existing fenced worker lease."""

    if session.in_transaction():
        raise RuntimeError(
            "XLSX CSV transformation completion requires ownership of the session transaction."
        )
    if not isinstance(
        result,
        (
            XlsxCsvTransformationResult,
            CsvJsonTransformationResult,
            JsonCsvTransformationResult,
            RegisteredTransformationResult,
        ),
    ):
        raise XlsxCsvTransformationCompletionIntegrityError(
            "Transformation output must contain serialized bytes."
        )
    transformation_output = result.transformation_output
    output_extension, output_media_type = _validate_transformation_output(result)
    if isinstance(result, RegisteredTransformationResult):
        content = result.transformation_output.content
    elif isinstance(result, CsvJsonTransformationResult):
        content = result.json_bytes
    else:
        content = result.csv_bytes

    async with session.begin():
        context = await session.execute(
            select(XlsxCsvTransformation, FileAsset)
            .join(FileAsset, FileAsset.id == XlsxCsvTransformation.source_file_asset_id)
            .where(
                XlsxCsvTransformation.id == result.transformation_id,
                XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
            )
        )
        row = context.one_or_none()
        if row is None:
            raise XlsxCsvTransformationCompletionIntegrityError(
                "The transformation request does not match the claimed source operation."
            )
        transformation, source_asset = row
        worksheet: XlsxExtractionWorksheet | None = None
        if transformation.worksheet_id is not None:
            worksheet = await session.scalar(
                select(XlsxExtractionWorksheet)
                .join(XlsxExtraction, XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id)
                .where(
                    XlsxExtractionWorksheet.id == transformation.worksheet_id,
                    XlsxExtraction.file_asset_id == claim.file_asset_id,
                )
            )
            if worksheet is None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The selected worksheet no longer belongs to the source file."
                )
        expected_identifier = (
            result.transformation_output.transformation_id
            if isinstance(result, RegisteredTransformationResult)
            else "xlsx-to-csv"
            if isinstance(result, XlsxCsvTransformationResult)
            else CSV_TO_JSON_TRANSFORMATION_ID
            if isinstance(result, CsvJsonTransformationResult)
            else JSON_TO_CSV_TRANSFORMATION_ID
        )
        if transformation.transformation_identifier != expected_identifier:
            raise XlsxCsvTransformationCompletionIntegrityError(
                "Transformation result does not match the admitted transformation."
            )
        _validate_output_provenance(
            transformation_output,
            source_file_asset_id=source_asset.id,
            source_worksheet_id=worksheet.id if worksheet is not None else None,
            source_sha256=source_asset.sha256,
        )
        if source_asset.status != FileAssetStatus.AVAILABLE:
            raise XlsxCsvTransformationCompletionAssetNotAvailableError(
                "The source file asset is unavailable during transformation completion."
            )
        if (
            source_asset.original_filename is None
            or source_asset.storage_backend is None
            or source_asset.storage_key is None
        ):
            raise XlsxCsvTransformationCompletionIntegrityError(
                "The available source asset is missing required file metadata."
            )
        source_project_id = source_asset.project_id
        source_filename = source_asset.original_filename
        source_sha256 = source_asset.sha256
        storage_backend_name = source_asset.storage_backend
        worksheet_name = worksheet.name if worksheet is not None else None
        storage_key = str(transformation.id)

    size_bytes = len(content)
    sha256 = hashlib.sha256(content).hexdigest()
    storage = create_storage_backend_for(storage_backend_name, settings)

    try:

        async def begin_intent_write() -> None:
            await begin_transformation_storage_write(
                session,
                claim,
                transformation_id=result.transformation_id,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
                size_bytes=size_bytes,
                quota_bytes=settings.storage_project_quota_bytes,
                total_quota_bytes=settings.storage_total_quota_bytes,
            )

        async def mark_intent_published() -> None:
            await mark_transformation_storage_published(
                session,
                transformation_id=result.transformation_id,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
            )

        existing = await storage.inspect_with_intent(
            storage_key,
            before_write=begin_intent_write,
            after_write=mark_intent_published,
        )
        if existing is not None:
            _validate_stored_object(
                existing,
                storage_key=storage_key,
                size_bytes=size_bytes,
                sha256=sha256,
            )
        else:
            with TemporaryDirectory(prefix="forgestruct-transformation-") as temporary_directory:
                source = Path(temporary_directory) / f"output{output_extension}"
                source.write_bytes(content)
                stored = await storage.store_with_intent(
                    source,
                    storage_key,
                    before_write=begin_intent_write,
                    after_write=mark_intent_published,
                )
                _validate_stored_object(
                    stored,
                    storage_key=storage_key,
                    size_bytes=size_bytes,
                    sha256=sha256,
                )

        async with session.begin():
            locked_source_asset = await session.scalar(
                select(FileAsset).where(FileAsset.id == claim.file_asset_id).with_for_update()
            )
            if locked_source_asset is None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "Transformation source disappeared before completion."
                )
            if locked_source_asset.status != FileAssetStatus.AVAILABLE:
                raise XlsxCsvTransformationCompletionAssetNotAvailableError(
                    "The source file asset is unavailable during transformation completion."
                )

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
                    output_extension=output_extension,
                    output_media_type=output_media_type,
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
            if locked_transformation is None:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "Transformation provenance disappeared before completion."
                )
            if locked_source_asset.project_id != source_project_id:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The source project changed during transformation completion."
                )
            if locked_source_asset.sha256 != source_sha256:
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "The immutable source checksum changed during transformation completion."
                )

            if locked_transformation.worksheet_id is not None:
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
            elif not any(
                capability.identifier == locked_transformation.transformation_identifier
                for capability in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
            ):
                raise XlsxCsvTransformationCompletionIntegrityError(
                    "A transformation without a worksheet must be a registered file conversion."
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
                original_filename=_transformation_output_filename(
                    source_filename,
                    output_extension,
                    worksheet_name=worksheet_name,
                ),
                original_extension=output_extension,
                declared_media_type=output_media_type,
                size_bytes=size_bytes,
                sha256=sha256,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
                status=FileAssetStatus.AVAILABLE,
            )
            session.add(asset)
            await session.flush()
            locked_transformation.output_file_asset_id = asset.id
            await attach_transformation_output_intent(
                session,
                transformation_id=locked_transformation.id,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
                asset_id=asset.id,
            )
            await session.flush()

            return asset
    except XlsxCsvTransformationLeaseLostError:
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
    output_extension: str,
    output_media_type: str,
) -> None:
    expected_values = {
        "project_id": project_id,
        "original_extension": output_extension,
        "declared_media_type": output_media_type,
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
