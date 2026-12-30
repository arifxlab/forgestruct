from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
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
from backend.app.services.csv_json_transformer import CSV_TO_JSON_TRANSFORMATION_ID
from backend.app.services.json_csv_transformer import JSON_TO_CSV_TRANSFORMATION_ID
from backend.app.services.xlsx_csv_transformation_admission import (
    InvalidTransformationIdempotencyKeyError,
    TransformationIdempotencyConflictError,
    TransformationSourceFormatError,
    TransformationSourceNotAvailableError,
    TransformationSourceNotFoundError,
    XlsxCsvTransformationAdmissionError,
    admit_csv_json_transformation,
    admit_json_csv_transformation,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectNotFoundError

router = APIRouter(tags=["CSV JSON Transformations"])


class CsvJsonTransformationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encoding: Literal["utf-8", "utf-8-sig"] = "utf-8-sig"
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    has_header: bool = True

    @field_validator("delimiter")
    @classmethod
    def validate_delimiter(cls, value: str) -> str:
        if value in {'"', "\r", "\n", "\x00"}:
            raise ValueError("Delimiter must be one non-quote character.")
        return value


class JsonCsvTransformationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encoding: Literal["utf-8", "utf-8-sig"] = "utf-8-sig"
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    include_header: bool = True

    @field_validator("delimiter")
    @classmethod
    def validate_delimiter(cls, value: str) -> str:
        if value in {'"', "\r", "\n", "\x00"}:
            raise ValueError("Delimiter must be one non-quote character.")
        return value


class CsvJsonOutputAssetResponse(BaseModel):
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


class CsvJsonTransformationResponse(BaseModel):
    id: UUID
    source_file_asset_id: UUID
    transformation_identifier: str
    processing_operation_id: UUID
    processing_operation_status: ProcessingOperationStatus
    processing_operation_attempt_count: int
    processing_operation_last_error_code: str | None
    output_file_asset_id: UUID | None
    output_file_asset: CsvJsonOutputAssetResponse | None
    created_at: datetime
    updated_at: datetime


JsonCsvTransformationResponse = CsvJsonTransformationResponse


_CsvJsonRecords = tuple[
    XlsxCsvTransformation,
    ProcessingOperation,
    FileAsset,
    FileAsset | None,
]


async def _load_csv_json_records(
    session: AsyncSession,
    *,
    file_asset_id: UUID,
    transformation_id: UUID,
    expected_identifier: str = CSV_TO_JSON_TRANSFORMATION_ID,
) -> _CsvJsonRecords | None:
    source_asset = aliased(FileAsset)
    output_asset = aliased(FileAsset)
    operation = aliased(ProcessingOperation)
    result = await session.execute(
        select(XlsxCsvTransformation, operation, source_asset, output_asset)
        .join(source_asset, source_asset.id == XlsxCsvTransformation.source_file_asset_id)
        .join(operation, operation.id == XlsxCsvTransformation.processing_operation_id)
        .outerjoin(output_asset, output_asset.id == XlsxCsvTransformation.output_file_asset_id)
        .where(
            XlsxCsvTransformation.id == transformation_id,
            XlsxCsvTransformation.source_file_asset_id == file_asset_id,
            XlsxCsvTransformation.transformation_identifier == expected_identifier,
            XlsxCsvTransformation.worksheet_id.is_(None),
            operation.file_asset_id == file_asset_id,
            operation.operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
        )
    )
    return result.one_or_none()


def _build_response(
    records: _CsvJsonRecords,
    *,
    expected_media_type: str = "application/json",
) -> CsvJsonTransformationResponse:
    transformation, operation, source_asset, output_asset = records
    if transformation.output_file_asset_id is not None and output_asset is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation output is not available.",
        )
    if output_asset is not None and (
        output_asset.id != transformation.output_file_asset_id
        or output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != expected_media_type
        or output_asset.original_filename is None
        or output_asset.storage_backend is None
        or output_asset.storage_key is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation output is not available.",
        )
    return CsvJsonTransformationResponse(
        id=transformation.id,
        source_file_asset_id=transformation.source_file_asset_id,
        transformation_identifier=transformation.transformation_identifier,
        processing_operation_id=operation.id,
        processing_operation_status=operation.status,
        processing_operation_attempt_count=operation.attempt_count,
        processing_operation_last_error_code=operation.last_error_code,
        output_file_asset_id=output_asset.id if output_asset is not None else None,
        output_file_asset=(
            CsvJsonOutputAssetResponse.model_validate(output_asset)
            if output_asset is not None
            else None
        ),
        created_at=transformation.created_at,
        updated_at=transformation.updated_at,
    )


@router.post(
    "/{file_asset_id}/csv-json-transformations",
    response_model=CsvJsonTransformationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def create_csv_json_transformation_endpoint(
    file_asset_id: UUID,
    request: CsvJsonTransformationRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CsvJsonTransformationResponse:
    try:
        transformation = await admit_csv_json_transformation(
            session,
            source_file_asset_id=file_asset_id,
            idempotency_key=idempotency_key,
            options=request.model_dump(),
        )
    except TransformationIdempotencyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The idempotency key was already used for a different transformation.",
        ) from None
    except TransformationSourceNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except TransformationSourceNotAvailableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source asset is not available for transformation.",
        ) from None
    except (TransformationSourceFormatError, InvalidTransformationIdempotencyKeyError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The CSV transformation request is invalid.",
        ) from None
    except XlsxCsvTransformationAdmissionError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The CSV transformation request is invalid.",
        ) from None

    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation.id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_response(records)


@router.get(
    "/{file_asset_id}/csv-json-transformations/{transformation_id}",
    response_model=CsvJsonTransformationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_csv_json_transformation_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CsvJsonTransformationResponse:
    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_response(records)


@router.get(
    "/{file_asset_id}/csv-json-transformations/{transformation_id}/content",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_csv_json_transformation_content_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    transformation, operation, source_asset, output_asset = records
    if (
        operation.status != ProcessingOperationStatus.COMPLETED
        or transformation.output_file_asset_id is None
        or output_asset is None
        or output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != "application/json"
        or output_asset.storage_backend is None
        or output_asset.storage_key is None
        or output_asset.original_filename is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The JSON transformation is not ready for download.",
        )

    storage = create_storage_backend_for(output_asset.storage_backend, settings)
    # Sending can take a slow client minutes, and must not hold a database connection.
    await session.close()
    temporary_directory = TemporaryDirectory(prefix="forgestruct-json-download-")
    download_path = Path(temporary_directory.name) / "output.json"
    try:
        await storage.copy_to(output_asset.storage_key, download_path)
    except StorageObjectNotFoundError:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="JSON content not found.",
        ) from None
    except BaseException:
        temporary_directory.cleanup()
        raise

    return TemporaryFileResponse(
        download_path,
        directory=temporary_directory,
        media_type="application/json",
        filename=output_asset.original_filename,
    )


@router.post(
    "/{file_asset_id}/json-csv-transformations",
    response_model=JsonCsvTransformationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def create_json_csv_transformation_endpoint(
    file_asset_id: UUID,
    request: JsonCsvTransformationRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> JsonCsvTransformationResponse:
    try:
        transformation = await admit_json_csv_transformation(
            session,
            source_file_asset_id=file_asset_id,
            idempotency_key=idempotency_key,
            options=request.model_dump(),
        )
    except TransformationIdempotencyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The idempotency key was already used for a different transformation.",
        ) from None
    except TransformationSourceNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except TransformationSourceNotAvailableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source asset is not available for transformation.",
        ) from None
    except (TransformationSourceFormatError, InvalidTransformationIdempotencyKeyError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The JSON transformation request is invalid.",
        ) from None
    except XlsxCsvTransformationAdmissionError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The JSON transformation request is invalid.",
        ) from None

    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation.id,
        expected_identifier=JSON_TO_CSV_TRANSFORMATION_ID,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_response(records, expected_media_type="text/csv")


@router.get(
    "/{file_asset_id}/json-csv-transformations/{transformation_id}",
    response_model=JsonCsvTransformationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_json_csv_transformation_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> JsonCsvTransformationResponse:
    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
        expected_identifier=JSON_TO_CSV_TRANSFORMATION_ID,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    return _build_response(records, expected_media_type="text/csv")


@router.get(
    "/{file_asset_id}/json-csv-transformations/{transformation_id}/content",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_json_csv_transformation_content_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    records = await _load_csv_json_records(
        session,
        file_asset_id=file_asset_id,
        transformation_id=transformation_id,
        expected_identifier=JSON_TO_CSV_TRANSFORMATION_ID,
    )
    if records is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transformation not found.",
        )
    transformation, operation, source_asset, output_asset = records
    if (
        operation.status != ProcessingOperationStatus.COMPLETED
        or transformation.output_file_asset_id is None
        or output_asset is None
        or output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != "text/csv"
        or output_asset.storage_backend is None
        or output_asset.storage_key is None
        or output_asset.original_filename is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The CSV transformation is not ready for download.",
        )

    storage = create_storage_backend_for(output_asset.storage_backend, settings)
    # Sending can take a slow client minutes, and must not hold a database connection.
    await session.close()
    temporary_directory = TemporaryDirectory(prefix="forgestruct-json-csv-download-")
    download_path = Path(temporary_directory.name) / "output.csv"
    try:
        await storage.copy_to(output_asset.storage_key, download_path)
    except StorageObjectNotFoundError:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="CSV content not found.",
        ) from None
    except BaseException:
        temporary_directory.cleanup()
        raise

    return TemporaryFileResponse(
        download_path,
        directory=temporary_directory,
        media_type="text/csv",
        filename=output_asset.original_filename,
    )
