import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.core.config import Settings, get_settings
from backend.app.core.temporary_download import TemporaryFileResponse
from backend.app.db.session import get_db_session
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction, XlsxExtractionWorksheet
from backend.app.services.transformation_engine import UnsupportedTransformationError
from backend.app.services.xlsx_csv_transformation_admission import (
    InvalidTransformationIdempotencyKeyError,
    TransformationIdempotencyConflictError,
    TransformationSourceFormatError,
    TransformationSourceNotAvailableError,
    TransformationSourceNotFoundError,
    XlsxCsvTransformationAdmissionError,
    XlsxExtractionNotCompletedError,
    XlsxWorksheetNotFoundError,
    admit_registered_transformation,
)
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectNotFoundError

router = APIRouter(tags=["Transformations"])

_TransformationRecords = tuple[
    XlsxCsvTransformation,
    XlsxExtractionWorksheet | None,
    ProcessingOperation,
    FileAsset,
    FileAsset | None,
]


class TransformationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transformation_identifier: str = Field(min_length=1, max_length=100)
    worksheet_id: UUID | None = None
    options: dict[str, str | bool] = Field(default_factory=dict, max_length=4)


class TransformationOutputAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    original_filename: str
    original_extension: str | None
    declared_media_type: str | None
    size_bytes: int
    sha256: str
    status: FileAssetStatus
    created_at: datetime


class TransformationResponse(BaseModel):
    id: UUID
    source_file_asset_id: UUID
    transformation_identifier: str
    transformation_options: dict[str, object]
    worksheet_id: UUID | None
    worksheet_name: str | None
    processing_operation_id: UUID
    processing_operation_status: ProcessingOperationStatus
    processing_operation_attempt_count: int
    processing_operation_last_error_code: str | None
    output_file_asset_id: UUID | None
    output_file_asset: TransformationOutputAssetResponse | None
    created_at: datetime
    updated_at: datetime


async def _load_transformation_records(
    session: AsyncSession,
    *,
    file_asset_id: UUID,
    transformation_id: UUID,
) -> _TransformationRecords | None:
    source_asset = aliased(FileAsset)
    output_asset = aliased(FileAsset)
    operation = aliased(ProcessingOperation)
    worksheet = aliased(XlsxExtractionWorksheet)
    extraction = aliased(XlsxExtraction)
    query = await session.execute(
        select(XlsxCsvTransformation, worksheet, operation, source_asset, output_asset)
        .join(source_asset, source_asset.id == XlsxCsvTransformation.source_file_asset_id)
        .join(operation, operation.id == XlsxCsvTransformation.processing_operation_id)
        .outerjoin(worksheet, worksheet.id == XlsxCsvTransformation.worksheet_id)
        .outerjoin(extraction, extraction.id == worksheet.extraction_id)
        .outerjoin(output_asset, output_asset.id == XlsxCsvTransformation.output_file_asset_id)
        .where(
            XlsxCsvTransformation.id == transformation_id,
            XlsxCsvTransformation.source_file_asset_id == file_asset_id,
            operation.file_asset_id == file_asset_id,
            operation.operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
            (XlsxCsvTransformation.worksheet_id.is_(None))
            | (extraction.file_asset_id == file_asset_id),
        )
    )
    row = query.one_or_none()
    if row is None:
        return None
    transformation, worksheet_record, operation_record, source_record, output_record = row
    return (
        transformation,
        worksheet_record,
        operation_record,
        source_record,
        output_record,
    )


def _build_transformation_response(records: _TransformationRecords) -> TransformationResponse:
    transformation, worksheet, operation, source_asset, output_asset = records
    capability = next(
        (
            item
            for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
            if item.identifier == transformation.transformation_identifier
        ),
        None,
    )
    if capability is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation capability is no longer available.",
        )
    if transformation.output_file_asset_id is not None and output_asset is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation output is not available.",
        )
    if output_asset is not None and (
        output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != capability.output_media_type
        or output_asset.sha256 is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation output is not available.",
        )
    return TransformationResponse(
        id=transformation.id,
        source_file_asset_id=transformation.source_file_asset_id,
        transformation_identifier=transformation.transformation_identifier,
        transformation_options=dict(transformation.transformation_options or {}),
        worksheet_id=transformation.worksheet_id,
        worksheet_name=worksheet.name if worksheet is not None else None,
        processing_operation_id=operation.id,
        processing_operation_status=operation.status,
        processing_operation_attempt_count=operation.attempt_count,
        processing_operation_last_error_code=operation.last_error_code,
        output_file_asset_id=output_asset.id if output_asset is not None else None,
        output_file_asset=(
            TransformationOutputAssetResponse.model_validate(output_asset)
            if output_asset is not None
            else None
        ),
        created_at=transformation.created_at,
        updated_at=transformation.updated_at,
    )


def _verify_download_file(
    path: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    maximum_size: int,
) -> bool:
    if expected_size > maximum_size or path.stat().st_size != expected_size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as content:
        for chunk in iter(lambda: content.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected_sha256


@router.post(
    "/{file_asset_id}/transformations",
    response_model=TransformationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def create_transformation_endpoint(
    file_asset_id: UUID,
    request: TransformationRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TransformationResponse:
    try:
        transformation = await admit_registered_transformation(
            session,
            source_file_asset_id=file_asset_id,
            transformation_identifier=request.transformation_identifier,
            idempotency_key=idempotency_key,
            options=request.options,
            worksheet_id=request.worksheet_id,
        )
    except TransformationIdempotencyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The idempotency key was already used for a different transformation.",
        ) from None
    except (TransformationSourceNotFoundError, XlsxWorksheetNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset or worksheet not found.",
        ) from None
    except (TransformationSourceNotAvailableError, XlsxExtractionNotCompletedError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source asset is unavailable or its required extraction is incomplete.",
        ) from None
    except InvalidTransformationIdempotencyKeyError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The Idempotency-Key header is invalid.",
        ) from None
    except TransformationSourceFormatError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The source format does not match the selected transformation.",
        ) from None
    except (UnsupportedTransformationError, XlsxCsvTransformationAdmissionError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The transformation request is invalid or unsupported.",
        ) from None

    records = await _load_transformation_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation.id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_transformation_response(records)


@router.get(
    "/{file_asset_id}/transformations/{transformation_id}",
    response_model=TransformationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_transformation_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TransformationResponse:
    records = await _load_transformation_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_transformation_response(records)


@router.get(
    "/{file_asset_id}/transformations/{transformation_id}/content",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_transformation_content_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    records = await _load_transformation_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    transformation, _, operation, source_asset, output_asset = records
    capability = next(
        (
            item
            for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
            if item.identifier == transformation.transformation_identifier
        ),
        None,
    )
    if (
        capability is None
        or operation.status != ProcessingOperationStatus.COMPLETED
        or transformation.output_file_asset_id is None
        or output_asset is None
        or output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != capability.output_media_type
        or output_asset.sha256 is None
        or output_asset.storage_backend is None
        or output_asset.storage_key is None
        or output_asset.original_filename is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The transformation output is not ready for download.",
        )

    storage = create_storage_backend_for(output_asset.storage_backend, settings)
    # Sending can take a slow client minutes, and must not hold a database connection.
    await session.close()
    temporary_directory = TemporaryDirectory(prefix="forgestruct-transformation-download-")
    download_path = Path(temporary_directory.name) / f"result{capability.output_extension}"
    try:
        await storage.copy_to(output_asset.storage_key, download_path)
    except StorageObjectNotFoundError:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation content not found.",
        ) from None
    except Exception:
        temporary_directory.cleanup()
        raise
    maximum_size = (
        settings.processing_xlsx_max_output_bytes
        if capability.target_format.value == "xlsx"
        else settings.processing_csv_max_output_bytes
    )
    is_valid = await asyncio.to_thread(
        _verify_download_file,
        download_path,
        expected_size=output_asset.size_bytes,
        expected_sha256=output_asset.sha256,
        maximum_size=maximum_size,
    )
    if not is_valid:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation content failed integrity validation.",
        )

    return TemporaryFileResponse(
        download_path,
        directory=temporary_directory,
        media_type=capability.output_media_type,
        filename=output_asset.original_filename,
    )
