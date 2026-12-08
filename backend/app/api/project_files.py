from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_project_reader
from backend.app.models.enums import WorkspaceRole
from backend.app.schemas.catalog import ProjectFilePageResponse
from backend.app.services.catalog import list_project_files

router = APIRouter(tags=["Project Files"])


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
