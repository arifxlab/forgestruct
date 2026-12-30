from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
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
from backend.app.services.xlsx_csv_transformation_admission import (
    InvalidTransformationIdempotencyKeyError,
    TransformationIdempotencyConflictError,
    TransformationSourceNotAvailableError,
    TransformationSourceNotFoundError,
    XlsxCsvTransformationAdmissionError,
    XlsxExtractionNotCompletedError,
    XlsxWorksheetNotFoundError,
    admit_xlsx_csv_transformation,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectNotFoundError

router = APIRouter(tags=["XLSX CSV Transformations"])

_TransformationRecords = tuple[
    XlsxCsvTransformation,
    XlsxExtractionWorksheet,
    ProcessingOperation,
    FileAsset,
    FileAsset | None,
]


class XlsxCsvTransformationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worksheet_id: UUID


class XlsxCsvOutputAssetResponse(BaseModel):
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


class XlsxCsvTransformationResponse(BaseModel):
    id: UUID
    source_file_asset_id: UUID
    worksheet_id: UUID
    worksheet_name: str
    processing_operation_id: UUID
    processing_operation_status: ProcessingOperationStatus
    processing_operation_attempt_count: int
    processing_operation_last_error_code: str | None
    output_file_asset_id: UUID | None
    output_file_asset: XlsxCsvOutputAssetResponse | None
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
    query = await session.execute(
        select(
            XlsxCsvTransformation,
            XlsxExtractionWorksheet,
            operation,
            source_asset,
            output_asset,
        )
        .join(
            source_asset,
            source_asset.id == XlsxCsvTransformation.source_file_asset_id,
        )
        .join(
            XlsxExtractionWorksheet,
            XlsxExtractionWorksheet.id == XlsxCsvTransformation.worksheet_id,
        )
        .join(
            XlsxExtraction,
            XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id,
        )
        .join(
            operation,
            operation.id == XlsxCsvTransformation.processing_operation_id,
        )
        .outerjoin(
            output_asset,
            output_asset.id == XlsxCsvTransformation.output_file_asset_id,
        )
        .where(
            XlsxCsvTransformation.id == transformation_id,
            XlsxCsvTransformation.source_file_asset_id == file_asset_id,
            XlsxExtraction.file_asset_id == file_asset_id,
            operation.file_asset_id == file_asset_id,
            operation.operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
        )
    )
    row = query.one_or_none()
    if row is None:
        return None
    transformation, worksheet, operation_record, source_record, output_record = row
    return (
        transformation,
        worksheet,
        operation_record,
        source_record,
        output_record,
    )


def _build_transformation_response(
    records: _TransformationRecords,
) -> XlsxCsvTransformationResponse:
    transformation, worksheet, operation, source_asset, output_asset = records
    if output_asset is not None and (
        output_asset.project_id != source_asset.project_id
        or output_asset.status != FileAssetStatus.AVAILABLE
        or output_asset.declared_media_type != "text/csv"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transformation output is not available.",
        )

    return XlsxCsvTransformationResponse(
        id=transformation.id,
        source_file_asset_id=transformation.source_file_asset_id,
        worksheet_id=transformation.worksheet_id,
        worksheet_name=worksheet.name,
        processing_operation_id=operation.id,
        processing_operation_status=operation.status,
        processing_operation_attempt_count=operation.attempt_count,
        processing_operation_last_error_code=operation.last_error_code,
        output_file_asset_id=output_asset.id if output_asset is not None else None,
        output_file_asset=(
            XlsxCsvOutputAssetResponse.model_validate(output_asset)
            if output_asset is not None
            else None
        ),
        created_at=transformation.created_at,
        updated_at=transformation.updated_at,
    )


@router.post(
    "/{file_asset_id}/xlsx-csv-transformations",
    response_model=XlsxCsvTransformationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def create_xlsx_csv_transformation_endpoint(
    file_asset_id: UUID,
    request: XlsxCsvTransformationRequest,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> XlsxCsvTransformationResponse:
    """Admit an idempotent export of one persisted worksheet as CSV."""

    try:
        transformation = await admit_xlsx_csv_transformation(
            session,
            source_file_asset_id=file_asset_id,
            worksheet_id=request.worksheet_id,
            idempotency_key=idempotency_key,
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
            detail="The source asset does not have an available completed XLSX extraction.",
        ) from None
    except InvalidTransformationIdempotencyKeyError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The Idempotency-Key header is invalid.",
        ) from None
    except XlsxCsvTransformationAdmissionError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The worksheet transformation request is invalid.",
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
    "/{file_asset_id}/xlsx-csv-transformations/{transformation_id}",
    response_model=XlsxCsvTransformationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_xlsx_csv_transformation_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> XlsxCsvTransformationResponse:
    """Retrieve the status and artifact metadata for one worksheet export."""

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
    "/{file_asset_id}/xlsx-csv-transformations/{transformation_id}/content",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_xlsx_csv_transformation_content_endpoint(
    file_asset_id: UUID,
    transformation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    """Download a completed CSV worksheet transformation."""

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
    temporary_directory = TemporaryDirectory(prefix="forgestruct-csv-download-")
    download_path = Path(temporary_directory.name) / "worksheet.csv"
    try:
        await storage.copy_to(output_asset.storage_key, download_path)
    except StorageObjectNotFoundError:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="CSV content not found.",
        ) from None
    except Exception:
        temporary_directory.cleanup()
        raise

    return TemporaryFileResponse(
        download_path,
        directory=temporary_directory,
        media_type="text/csv",
        filename=output_asset.original_filename,
    )
