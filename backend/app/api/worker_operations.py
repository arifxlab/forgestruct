from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_platform_operator
from backend.app.core.config import get_settings
from backend.app.core.exceptions import PublicHTTPException
from backend.app.db.session import get_db_session
from backend.app.models.enums import (
    ProcessingOperationActor,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.user import User
from backend.app.services.processing_operation_events import (
    MAX_REASON_LENGTH,
    list_processing_operation_events,
    normalize_manual_reason,
)
from backend.app.services.processing_operations_admin import (
    OperationActionResult,
    OperationNotEligibleError,
    OperationNotFoundError,
    get_processing_operation_details,
    list_processing_operations,
    processing_operations_dashboard,
    recover_processing_operation,
    retry_failed_processing_operation,
)

router = APIRouter(tags=["Worker Operations"])


class OperationItem(BaseModel):
    id: UUID
    file_asset_id: UUID | None
    project_id: UUID
    workspace_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    lease_generation: int
    lease_expires_at: datetime | None
    next_attempt_at: datetime | None
    last_attempt_started_at: datetime | None
    last_attempt_finished_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    recovery_count: int
    last_recovered_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OperationPage(BaseModel):
    items: list[OperationItem]
    total: int
    limit: int
    offset: int


class OperationEventItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    operation_id: UUID
    operation_type: ProcessingOperationType
    project_id: UUID | None
    file_asset_id: UUID | None
    actor_type: ProcessingOperationActor
    actor_user_id: UUID | None
    action: ProcessingOperationEventAction
    previous_status: ProcessingOperationStatus
    new_status: ProcessingOperationStatus
    previous_lease_generation: int
    new_lease_generation: int
    previous_lease_owner: str | None
    attempt_count: int
    error_code: str | None
    reason: str | None
    created_at: datetime


class OperationEventPage(BaseModel):
    items: list[OperationEventItem]
    total: int
    limit: int
    offset: int


class OperationActionRequest(BaseModel):
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_REASON_LENGTH),
        AfterValidator(normalize_manual_reason),
    ]


class OperationActionResponse(BaseModel):
    operation_id: UUID
    outcome: str
    status: ProcessingOperationStatus
    next_attempt_at: datetime | None
    lease_generation: int | None


def _action_response(operation_id: UUID, result: OperationActionResult) -> OperationActionResponse:
    return OperationActionResponse(
        operation_id=operation_id,
        outcome=result.outcome,
        status=result.status,
        next_attempt_at=result.next_attempt_at,
        lease_generation=result.lease_generation,
    )


@router.get("/dashboard")
async def worker_dashboard(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    return await processing_operations_dashboard(session)


@router.get("", response_model=OperationPage)
async def list_operations(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    operation_status: Annotated[ProcessingOperationStatus | None, Query(alias="status")] = None,
    operation_type: ProcessingOperationType | None = None,
    workspace_id: UUID | None = None,
    project_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> OperationPage:
    items, total = await list_processing_operations(
        session,
        status=operation_status,
        operation_type=operation_type,
        workspace_id=workspace_id,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )
    return OperationPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/events", response_model=OperationEventPage)
async def list_operation_events(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    operation_id: UUID | None = None,
    project_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> OperationEventPage:
    """Return the retry and recovery history, also of operations that were purged."""

    events, total = await list_processing_operation_events(
        session, operation_id=operation_id, project_id=project_id, limit=limit, offset=offset
    )
    return OperationEventPage(
        items=[OperationEventItem.model_validate(event) for event in events],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{operation_id}", response_model=OperationItem)
async def operation_details(
    operation_id: UUID,
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object]:
    try:
        return await get_processing_operation_details(session, operation_id)
    except OperationNotFoundError:
        raise HTTPException(status_code=404, detail="Processing operation not found.") from None


async def _perform_action(
    action: Callable[..., Awaitable[OperationActionResult]],
    operation_id: UUID,
    session: AsyncSession,
    operator: User,
    request: OperationActionRequest,
) -> OperationActionResponse:
    try:
        result = await action(
            session,
            operation_id,
            actor_user_id=operator.id,
            reason=request.reason,
            settings=get_settings(),
        )
        return _action_response(operation_id, result)
    except OperationNotFoundError:
        raise HTTPException(status_code=404, detail="Processing operation not found.") from None
    except OperationNotEligibleError as error:
        # Every message of this error is a fixed text for the operator.
        raise PublicHTTPException(409, code="conflict", message=str(error)) from None


@router.post("/{operation_id}/retry", response_model=OperationActionResponse)
async def retry_operation(
    operation_id: UUID,
    request: OperationActionRequest,
    operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OperationActionResponse:
    return await _perform_action(
        retry_failed_processing_operation, operation_id, session, operator, request
    )


@router.post("/{operation_id}/recover", response_model=OperationActionResponse)
async def recover_operation(
    operation_id: UUID,
    request: OperationActionRequest,
    operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OperationActionResponse:
    return await _perform_action(
        recover_processing_operation, operation_id, session, operator, request
    )
