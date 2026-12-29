from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.file_registration import get_staging_backend
from backend.app.api.registration_recovery import delete_discarded_content
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_reader, require_project_writer
from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import PublicHTTPException
from backend.app.db.session import get_db_session
from backend.app.models.enums import IngestionSourceType, IngestionStatus
from backend.app.models.user import User
from backend.app.services.ingestion_batches import (
    BatchNotEligibleError,
    BatchNotFoundError,
    BatchSummary,
    cancel_batch,
    complete_batch,
    create_batch,
    get_batch,
    list_batches,
)
from backend.app.staging.protocols import DurableStagingBackend

router = APIRouter(prefix="/projects/{project_id}/ingestion-batches", tags=["Ingestion Batches"])


class BatchCreateRequest(BaseModel):
    source_type: IngestionSourceType
    name: str | None = Field(default=None, max_length=255)
    expected_file_count: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class BatchResponse(BaseModel):
    """A batch with totals computed from its files. Each file has its own registration status."""

    id: UUID
    project_id: UUID
    source_type: IngestionSourceType
    status: IngestionStatus
    name: str | None
    expected_file_count: int | None
    file_count: int
    total_bytes: int
    by_status: dict[str, int]
    created_at: datetime
    completed_at: datetime | None


class BatchPageResponse(BaseModel):
    items: list[BatchResponse]
    total: int
    limit: int
    offset: int


def _response(summary: BatchSummary) -> BatchResponse:
    batch = summary.batch
    return BatchResponse(
        id=batch.id,
        project_id=batch.project_id,
        source_type=batch.source_type,
        status=batch.status,
        name=batch.name,
        expected_file_count=batch.expected_file_count,
        file_count=summary.file_count,
        total_bytes=summary.total_bytes,
        by_status=summary.by_status,
        created_at=batch.created_at,
        completed_at=batch.completed_at,
    )


def _batch_error(error: Exception) -> Exception:
    if isinstance(error, BatchNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion batch not found."
        )
    return PublicHTTPException(
        status.HTTP_409_CONFLICT, code="batch_not_eligible", message=str(error)
    )


@router.post(
    "",
    response_model=BatchResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_writer)],
)
async def create_ingestion_batch(
    project_id: UUID,
    request: BatchCreateRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> BatchResponse:
    if (request.expected_file_count or 0) > settings.batch_max_files:
        raise PublicHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="batch_too_large",
            message=f"A batch can hold at most {settings.batch_max_files} files.",
        )
    try:
        summary = await create_batch(
            session,
            project_id=project_id,
            source_type=request.source_type,
            name=request.name,
            expected_file_count=request.expected_file_count,
        )
    except (BatchNotFoundError, BatchNotEligibleError) as error:
        raise _batch_error(error) from None
    return _response(summary)


@router.get("", response_model=BatchPageResponse, dependencies=[Depends(require_project_reader)])
async def list_ingestion_batches(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> BatchPageResponse:
    page = await list_batches(session, project_id=project_id, limit=limit, offset=offset)
    return BatchPageResponse(
        items=[_response(summary) for summary in page.items],
        total=page.total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{batch_id}", response_model=BatchResponse, dependencies=[Depends(require_project_reader)]
)
async def get_ingestion_batch(
    project_id: UUID,
    batch_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BatchResponse:
    try:
        return _response(await get_batch(session, project_id=project_id, batch_id=batch_id))
    except BatchNotFoundError as error:
        raise _batch_error(error) from None


@router.post(
    "/{batch_id}/complete",
    response_model=BatchResponse,
    dependencies=[Depends(require_project_writer)],
)
async def complete_ingestion_batch(
    project_id: UUID,
    batch_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BatchResponse:
    """Close the batch to new files; files already accepted continue on their own."""

    try:
        return _response(await complete_batch(session, project_id=project_id, batch_id=batch_id))
    except (BatchNotFoundError, BatchNotEligibleError) as error:
        raise _batch_error(error) from None


@router.post(
    "/{batch_id}/cancel",
    response_model=BatchResponse,
    dependencies=[Depends(require_project_writer)],
)
async def cancel_ingestion_batch(
    project_id: UUID,
    batch_id: UUID,
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    staging: Annotated[DurableStagingBackend, Depends(get_staging_backend)],
) -> BatchResponse:
    """Close the batch and discard its unfinished files; registered files stay."""

    try:
        summary, discarded = await cancel_batch(
            session, project_id=project_id, batch_id=batch_id, actor_user_id=actor.id
        )
    except (BatchNotFoundError, BatchNotEligibleError) as error:
        raise _batch_error(error) from None
    await delete_discarded_content(discarded, staging, settings)
    return _response(summary)
