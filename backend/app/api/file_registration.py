import asyncio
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
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.core.upload_admission import ProjectUploadRoute
from backend.app.db.session import AsyncSessionFactory, get_db_session
from backend.app.models.enums import FileAssetStatus, FileRegistrationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.schemas.file_assets import FileAssetResponse
from backend.app.services.file_registration import (
    FileRegistrationError,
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
    find_admitted_registration,
)
from backend.app.services.project_storage_quota import ProjectStorageQuotaError
from backend.app.services.storage_write_intents import (
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
    settle_registration_staging_cleanup,
)
from backend.app.staging.exceptions import StagingUploadTooLargeError
from backend.app.staging.factory import create_staging_backend
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.staging.types import StagedObject

logger = get_logger(__name__)

_OUTCOME_CHECK_TIMEOUT_SECONDS = 10
_UNKNOWN_OUTCOME_RETRY_AFTER_SECONDS = 30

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
    recovery_count: int
    last_recovered_at: datetime | None
    last_error_code: str | None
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
) -> bool:
    """Best-effort cleanup for a staged object not owned by an operation."""

    cleanup_succeeded = True
    for cleanup in (staging.delete_ready, staging.delete_incoming):
        try:
            await cleanup(staging_key)
        except Exception:
            cleanup_succeeded = False
            logger.exception(
                "Unable to clean up unused staged object",
                extra={
                    "event": "staging_cleanup_failed",
                    "error_code": "staging_cleanup_failed",
                    "staging_key": staging_key,
                },
            )
    return cleanup_succeeded


async def _find_registration_after_failed_admission(
    admission_error: Exception,
    staging_key: str,
) -> FileRegistrationOperation | None:
    """Find out from a new database session whether a failed admission committed after all.

    Losing the connection during COMMIT raises an error even when PostgreSQL accepted the
    registration. None means that it certainly did not commit. If that cannot be established,
    the client is asked to retry, and the caller must keep the staged object.
    """

    try:
        async with (
            asyncio.timeout(_OUTCOME_CHECK_TIMEOUT_SECONDS),
            AsyncSessionFactory() as session,
        ):
            operation = await find_admitted_registration(session, staging_key)
    except Exception as check_error:
        logger.error(
            "Registration outcome is unknown; staged content was kept",
            extra={
                "event": "registration_outcome_unknown",
                "error_code": "registration_outcome_unknown",
                "staging_key": staging_key,
                **describe_exception(check_error),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The registration could not be confirmed. "
                "Retry the same upload with the same Idempotency-Key."
            ),
            headers={"Retry-After": str(_UNKNOWN_OUTCOME_RETRY_AFTER_SECONDS)},
        ) from None

    if operation is not None:
        logger.warning(
            "Registration had committed although its confirmation was lost",
            extra={
                "event": "registration_commit_recovered",
                "operation_id": str(operation.id),
                **describe_exception(admission_error),
            },
        )
    return operation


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
    staging_is_unowned = True
    staging_key = str(uuid4())
    staging_intent_reserved = False

    try:
        await reserve_registration_staging_intents(
            session,
            staging_key,
            reserved_bytes=settings.max_upload_size_bytes,
            quota_bytes=settings.staging_total_quota_bytes,
        )
        staging_intent_reserved = True
        await mark_registration_staging_writing(session, staging_key)
        staged_object = await staging.stage(
            _upload_chunks(upload),
            staging_key,
            settings.max_upload_size_bytes,
        )
        await staging.inspect_with_intent(
            staging_key,
            after_inspect=lambda metadata: mark_registration_staging_published(
                session,
                staging_key,
                size_bytes=metadata.size_bytes,
                quota_bytes=settings.staging_total_quota_bytes,
            ),
        )
        # From here a committed operation may own the staged object. Only proof that none
        # does allows its deletion; an error or cancellation is not proof.
        staging_is_unowned = False
        try:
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
                storage_project_quota_bytes=settings.storage_project_quota_bytes,
                storage_total_quota_bytes=settings.storage_total_quota_bytes,
            )
        except (FileRegistrationError, ProjectStorageQuotaError):
            # Admission rejects a request before it reaches COMMIT.
            staging_is_unowned = True
            raise
        except Exception as admission_error:
            committed_operation = await _find_registration_after_failed_admission(
                admission_error,
                staging_key,
            )
            if committed_operation is None:
                staging_is_unowned = True
                raise
            operation = committed_operation
        # A matching idempotency replay returns the original operation.
        # Its original staged object must remain untouched.
        staging_is_unowned = operation.staging_key != staged_object.staging_key
        return FileRegistrationResponse.model_validate(operation)
    except StagingUploadTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Upload exceeds the configured maximum file size.",
        ) from None
    except ProjectStorageQuotaError as error:
        logger.warning(
            "File registration rejected by storage quota",
            extra={
                "event": "storage_quota_rejected",
                "quota_error_type": type(error).__name__,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
            detail="Configured storage capacity is unavailable or has been reached.",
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
            if staging_intent_reserved and staging_is_unowned:
                cleanup_succeeded = await _cleanup_staged_object(staging, staging_key)
                try:
                    async with AsyncSessionFactory() as cleanup_session:
                        await settle_registration_staging_cleanup(
                            cleanup_session,
                            staging_key,
                            cleanup_succeeded=cleanup_succeeded,
                        )
                except Exception:
                    logger.exception(
                        "Unable to update staging write intents after request cleanup",
                        extra={
                            "event": "staging_intent_cleanup_failed",
                            "staging_key": staging_key,
                        },
                    )
        finally:
            await upload.close()


router.add_api_route(
    "/projects/{project_id}/files",
    register_project_file_endpoint,
    methods=["POST"],
    response_model=FileRegistrationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_project_writer)],
    route_class_override=ProjectUploadRoute,
)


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
    if asset is None or asset.status == FileAssetStatus.DELETED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        )
    return FileAssetResponse.model_validate(asset)
