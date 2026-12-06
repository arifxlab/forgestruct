from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import (
    require_file_asset_reader,
    require_project_reader,
    require_project_writer,
)
from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import get_logger
from backend.app.db.session import get_db_session
from backend.app.models.enums import FileAssetStatus, FileRegistrationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.services.file_registration import (
    IngestionBatchNotFoundError,
    IngestionBatchNotWritableError,
    InvalidFileMetadataError,
    ProjectArchivedError,
    ProjectNotFoundError,
)
from backend.app.services.file_registration_admission import (
    IdempotencyConflictError,
    InvalidIdempotencyKeyError,
    StagedObjectMetadataMismatchError,
    StagingObjectAlreadyClaimedError,
    admit_file_registration,
)
from backend.app.staging.exceptions import StagingUploadTooLargeError
from backend.app.staging.factory import create_staging_backend
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.staging.types import StagedObject

logger = get_logger(__name__)

router = APIRouter(tags=["File Registration"])


class FileRegistrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None
    status: FileRegistrationStatus
    idempotency_key: str
    original_filename: str
    original_extension: str | None
    declared_media_type: str | None
    size_bytes: int
    sha256: str
    storage_backend: str
    attempt_count: int


class FileRegistrationStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None
    status: FileRegistrationStatus
    original_filename: str
    size_bytes: int
    sha256: str
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class FileAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None
    registration_operation_id: UUID | None
    original_filename: str
    original_extension: str | None
    declared_media_type: str | None
    size_bytes: int
    sha256: str
    status: FileAssetStatus
    created_at: datetime
    updated_at: datetime


def get_staging_backend(
    settings: Annotated[Settings, Depends(get_settings)],
) -> DurableStagingBackend:
    """Provide the configured durable staging backend."""

    return create_staging_backend(settings)


async def _upload_chunks(upload: UploadFile) -> AsyncIterator[bytes]:
    """Yield upload content in bounded chunks."""

    while chunk := await upload.read(1024 * 1024):
        yield chunk


async def _cleanup_staged_object(
    staging: DurableStagingBackend,
    staging_key: str,
) -> None:
    """Best-effort cleanup for a staged object not owned by an operation."""

    try:
        await staging.delete_ready(staging_key)
    except Exception:
        logger.exception(
            "Unable to clean up unused staged object",
            extra={
                "event": "staging_cleanup_failed",
                "error_code": "staging_cleanup_failed",
            },
        )


@router.post(
    "/projects/{project_id}/files",
    response_model=FileRegistrationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_project_writer)],
)
async def register_project_file_endpoint(
    project_id: UUID,
    upload: Annotated[UploadFile, File()],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    staging: Annotated[DurableStagingBackend, Depends(get_staging_backend)],
    ingestion_batch_id: Annotated[UUID | None, Form()] = None,
) -> FileRegistrationResponse:
    """Stage an upload and admit it as a durable registration operation."""

    staged_object: StagedObject | None = None
    operation_owns_staging = False

    try:
        staged_object = await staging.stage(
            _upload_chunks(upload),
            str(uuid4()),
            settings.max_upload_size_bytes,
        )
        operation = await admit_file_registration(
            session,
            staging,
            project_id=project_id,
            staged_object=staged_object,
            idempotency_key=idempotency_key,
            original_filename=upload.filename or "",
            storage_backend=settings.storage_backend,
            ingestion_batch_id=ingestion_batch_id,
            declared_media_type=upload.content_type,
        )
        # A matching idempotency replay returns the original operation.
        # Its original staged object must remain untouched.
        operation_owns_staging = operation.staging_key == staged_object.staging_key
        return FileRegistrationResponse.model_validate(operation)
    except StagingUploadTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Upload exceeds the configured maximum file size.",
        ) from None
    except ProjectNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        ) from None
    except IngestionBatchNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingestion batch not found for this project.",
        ) from None
    except (
        ProjectArchivedError,
        IngestionBatchNotWritableError,
        IdempotencyConflictError,
        StagingObjectAlreadyClaimedError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The registration request conflicts with existing resource state.",
        ) from None
    except (
        InvalidIdempotencyKeyError,
        InvalidFileMetadataError,
        StagedObjectMetadataMismatchError,
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file registration request contains invalid metadata.",
        ) from None
    finally:
        try:
            if staged_object is not None and not operation_owns_staging:
                await _cleanup_staged_object(staging, staged_object.staging_key)
        finally:
            await upload.close()


@router.get(
    "/projects/{project_id}/file-registrations/{operation_id}",
    response_model=FileRegistrationStatusResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_project_reader)],
)
async def get_file_registration_status_endpoint(
    project_id: UUID,
    operation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileRegistrationStatusResponse:
    """Retrieve a registration operation belonging to the specified project."""

    operation = await session.scalar(
        select(FileRegistrationOperation).where(
            FileRegistrationOperation.id == operation_id,
            FileRegistrationOperation.project_id == project_id,
        )
    )
    if operation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File registration operation not found for this project.",
        ) from None

    return FileRegistrationStatusResponse.model_validate(operation)


@router.get(
    "/files/{file_asset_id}",
    response_model=FileAssetResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileAssetResponse:
    asset = await session.get(FileAsset, file_asset_id)
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        )
    return FileAssetResponse.model_validate(asset)
