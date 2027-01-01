from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.authorization import require_file_asset_writer, require_project_reader
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, WorkspaceRole
from backend.app.models.user import User
from backend.app.schemas.catalog import ProjectFilePageResponse
from backend.app.services.catalog import list_project_files
from backend.app.services.file_deletion import (
    FileDeletionAssetNotFoundError,
    FileDeletionError,
    FileDeletionIntentCoverageError,
    request_file_deletion,
)

router = APIRouter(tags=["Project Files"])


class FileDeletionResponse(BaseModel):
    operation_id: UUID
    status: ProcessingOperationStatus
    attempt_count: int


@router.get(
    "/projects/{project_id}/files",
    response_model=ProjectFilePageResponse,
    status_code=status.HTTP_200_OK,
)
async def list_project_file_assets(
    project_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_project_reader)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    after_created_at: Annotated[datetime | None, Query()] = None,
    after_id: Annotated[UUID | None, Query()] = None,
) -> ProjectFilePageResponse:
    if (after_created_at is None) != (after_id is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Both file pagination cursor values must be provided together.",
        )
    if after_created_at is not None and after_created_at.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file pagination timestamp must include a timezone.",
        )

    page = await list_project_files(
        session,
        project_id,
        limit=limit,
        after_created_at=after_created_at,
        after_id=after_id,
    )
    return ProjectFilePageResponse(
        items=page.items,
        limit=limit,
        next_after_created_at=page.next_after_created_at,
        next_after_id=page.next_after_id,
    )


@router.delete(
    "/files/{file_asset_id}",
    response_model=FileDeletionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_file_asset(
    file_asset_id: UUID,
    _writer_role: Annotated[WorkspaceRole, Depends(require_file_asset_writer)],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileDeletionResponse:
    try:
        operation = await request_file_deletion(session, file_asset_id, actor_user_id=user.id)
    except FileDeletionAssetNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from error
    except FileDeletionIntentCoverageError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="File deletion cannot be accepted because cleanup coverage is incomplete.",
        ) from error
    except FileDeletionError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File deletion could not be accepted due to a conflicting state.",
        ) from error

    return FileDeletionResponse(
        operation_id=operation.id,
        status=operation.status,
        attempt_count=operation.attempt_count,
    )
