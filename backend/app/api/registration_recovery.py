"""Registration status, history, retry and discard, for projects and for platform operators."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.file_registration import get_staging_backend
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import (
    require_platform_operator,
    require_project_reader,
    require_project_writer,
)
from backend.app.core.config import Settings, get_settings
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.exceptions import PublicHTTPException
from backend.app.core.logging import get_logger
from backend.app.db.session import AsyncSessionFactory, get_db_session
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    RegistrationEventAction,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.user import User
from backend.app.schemas.file_assets import FileInspectionFields
from backend.app.services.registration_recovery import (
    QuarantinePermissionError,
    RegistrationNotEligibleError,
    RegistrationNotFoundError,
    discard_registration,
    list_registration_events,
    list_registrations,
    retry_registration,
)
from backend.app.services.registration_storage_cleanup import RegistrationStorageCleanup
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.storage.factory import create_storage_backend

logger = get_logger(__name__)
router = APIRouter(tags=["File Registration"])
platform_router = APIRouter(tags=["Registration Operations"])


class FileRegistrationStatusResponse(FileInspectionFields):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None
    file_asset_id: UUID | None = None
    status: FileRegistrationStatus
    original_filename: str
    size_bytes: int
    sha256: str
    attempt_count: int
    recovery_count: int
    last_recovered_at: datetime | None
    next_attempt_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class FileRegistrationPageResponse(BaseModel):
    items: list[FileRegistrationStatusResponse]
    total: int
    limit: int
    offset: int


class RegistrationEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: RegistrationEventAction
    actor_user_id: UUID | None
    previous_status: FileRegistrationStatus
    new_status: FileRegistrationStatus
    error_code: str | None
    reason: str | None
    created_at: datetime


class RegistrationActionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


async def _responses(
    session: AsyncSession, operations: Sequence[FileRegistrationOperation]
) -> list[FileRegistrationStatusResponse]:
    rows = await session.execute(
        select(FileAsset.registration_operation_id, FileAsset.id).where(
            FileAsset.registration_operation_id.in_([operation.id for operation in operations]),
            FileAsset.status != FileAssetStatus.DELETED,
        )
    )
    asset_ids = {operation_id: asset_id for operation_id, asset_id in rows}
    responses = []
    for operation in operations:
        response = FileRegistrationStatusResponse.model_validate(operation)
        response.file_asset_id = asset_ids.get(operation.id)
        responses.append(response)
    return responses


async def _page(
    session: AsyncSession,
    *,
    project_id: UUID | None,
    ingestion_batch_id: UUID | None,
    statuses: list[FileRegistrationStatus],
    limit: int,
    offset: int,
) -> FileRegistrationPageResponse:
    page = await list_registrations(
        session,
        project_id=project_id,
        ingestion_batch_id=ingestion_batch_id,
        statuses=statuses,
        limit=limit,
        offset=offset,
    )
    return FileRegistrationPageResponse(
        items=await _responses(session, page.items), total=page.total, limit=limit, offset=offset
    )


def _action_error(error: Exception) -> Exception:
    if isinstance(error, RegistrationNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File registration operation not found.",
        )
    if isinstance(error, QuarantinePermissionError):
        return PublicHTTPException(
            status.HTTP_403_FORBIDDEN, code="quarantine_manager_required", message=str(error)
        )
    return PublicHTTPException(
        status.HTTP_409_CONFLICT, code="registration_not_eligible", message=str(error)
    )


_ACTION_ERRORS = (
    RegistrationNotFoundError,
    RegistrationNotEligibleError,
    QuarantinePermissionError,
)


async def _retry(
    session: AsyncSession,
    operation_id: UUID,
    *,
    project_id: UUID | None,
    actor: User,
    may_manage_quarantine: bool,
    request: RegistrationActionRequest,
    settings: Settings,
) -> FileRegistrationStatusResponse:
    try:
        operation = await retry_registration(
            session,
            operation_id,
            project_id=project_id,
            actor_user_id=actor.id,
            may_manage_quarantine=may_manage_quarantine,
            scanning_enabled=settings.malware_scanner != "disabled",
            reason=request.reason,
        )
    except _ACTION_ERRORS as error:
        raise _action_error(error) from None
    return (await _responses(session, [operation]))[0]


async def delete_discarded_content(
    operation_ids: Sequence[UUID], staging: DurableStagingBackend, settings: Settings
) -> None:
    """Try to free the space now. The registration worker retries whatever does not succeed."""

    cleanup = RegistrationStorageCleanup.from_settings(
        AsyncSessionFactory, staging, create_storage_backend(settings), settings
    )
    for operation_id in operation_ids:
        try:
            await cleanup.delete_discarded(operation_id)
        except Exception as error:
            logger.warning(
                "Discarded content was left to the registration worker",
                extra={
                    "event": "registration_discard_cleanup_deferred",
                    "operation_id": str(operation_id),
                    **describe_exception(error),
                },
            )


async def _discard(
    session: AsyncSession,
    operation_id: UUID,
    *,
    project_id: UUID | None,
    actor: User,
    may_manage_quarantine: bool,
    request: RegistrationActionRequest,
    staging: DurableStagingBackend,
    settings: Settings,
) -> FileRegistrationStatusResponse:
    try:
        operation = await discard_registration(
            session,
            operation_id,
            project_id=project_id,
            actor_user_id=actor.id,
            may_manage_quarantine=may_manage_quarantine,
            reason=request.reason,
        )
    except _ACTION_ERRORS as error:
        raise _action_error(error) from None
    response = (await _responses(session, [operation]))[0]
    await delete_discarded_content([operation_id], staging, settings)
    return response


def _is_manager(role: WorkspaceRole) -> bool:
    return role in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}


@router.get(
    "/projects/{project_id}/file-registrations",
    response_model=FileRegistrationPageResponse,
    dependencies=[Depends(require_project_reader)],
)
async def list_project_registrations(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registration_status: Annotated[
        list[FileRegistrationStatus] | None, Query(alias="status")
    ] = None,
    ingestion_batch_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> FileRegistrationPageResponse:
    return await _page(
        session,
        project_id=project_id,
        ingestion_batch_id=ingestion_batch_id,
        statuses=registration_status or [],
        limit=limit,
        offset=offset,
    )


async def _project_registration(
    session: AsyncSession, project_id: UUID, operation_id: UUID
) -> FileRegistrationOperation:
    operation = await session.scalar(
        select(FileRegistrationOperation).where(
            FileRegistrationOperation.id == operation_id,
            FileRegistrationOperation.project_id == project_id,
        )
    )
    # A deleted file's registration has lost its metadata and only waits for its purge.
    if operation is None or operation.original_filename is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File registration operation not found for this project.",
        )
    return operation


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

    operation = await _project_registration(session, project_id, operation_id)
    return (await _responses(session, [operation]))[0]


@router.get(
    "/projects/{project_id}/file-registrations/{operation_id}/events",
    response_model=list[RegistrationEventResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_file_registration_events(
    project_id: UUID,
    operation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[RegistrationEventResponse]:
    await _project_registration(session, project_id, operation_id)
    events = await list_registration_events(session, operation_id)
    return [RegistrationEventResponse.model_validate(event) for event in events]


@router.post(
    "/projects/{project_id}/file-registrations/{operation_id}/retry",
    response_model=FileRegistrationStatusResponse,
)
async def retry_file_registration(
    project_id: UUID,
    operation_id: UUID,
    request: RegistrationActionRequest,
    role: Annotated[WorkspaceRole, Depends(require_project_writer)],
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileRegistrationStatusResponse:
    return await _retry(
        session,
        operation_id,
        project_id=project_id,
        actor=actor,
        may_manage_quarantine=_is_manager(role),
        request=request,
        settings=settings,
    )


@router.post(
    "/projects/{project_id}/file-registrations/{operation_id}/discard",
    response_model=FileRegistrationStatusResponse,
)
async def discard_file_registration(
    project_id: UUID,
    operation_id: UUID,
    request: RegistrationActionRequest,
    role: Annotated[WorkspaceRole, Depends(require_project_writer)],
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    staging: Annotated[DurableStagingBackend, Depends(get_staging_backend)],
) -> FileRegistrationStatusResponse:
    return await _discard(
        session,
        operation_id,
        project_id=project_id,
        actor=actor,
        may_manage_quarantine=_is_manager(role),
        request=request,
        staging=staging,
        settings=settings,
    )


@platform_router.get("", response_model=FileRegistrationPageResponse)
async def list_platform_registrations(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    registration_status: Annotated[
        list[FileRegistrationStatus] | None, Query(alias="status")
    ] = None,
    project_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> FileRegistrationPageResponse:
    return await _page(
        session,
        project_id=project_id,
        ingestion_batch_id=None,
        statuses=registration_status or [],
        limit=limit,
        offset=offset,
    )


@platform_router.post("/{operation_id}/retry", response_model=FileRegistrationStatusResponse)
async def retry_platform_registration(
    operation_id: UUID,
    request: RegistrationActionRequest,
    operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileRegistrationStatusResponse:
    return await _retry(
        session,
        operation_id,
        project_id=None,
        actor=operator,
        may_manage_quarantine=True,
        request=request,
        settings=settings,
    )


@platform_router.post("/{operation_id}/discard", response_model=FileRegistrationStatusResponse)
async def discard_platform_registration(
    operation_id: UUID,
    request: RegistrationActionRequest,
    operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    staging: Annotated[DurableStagingBackend, Depends(get_staging_backend)],
) -> FileRegistrationStatusResponse:
    return await _discard(
        session,
        operation_id,
        project_id=None,
        actor=operator,
        may_manage_quarantine=True,
        request=request,
        staging=staging,
        settings=settings,
    )
