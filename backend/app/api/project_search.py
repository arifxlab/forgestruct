from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_project_reader
from backend.app.models.enums import WorkspaceRole
from backend.app.schemas.search import (
    ProjectSearchItem,
    ProjectSearchRequest,
    ProjectSearchResponse,
)
from backend.app.services.project_search import search_project_content

router = APIRouter(tags=["Project Search"])


@router.post(
    "/projects/{project_id}/search",
    response_model=ProjectSearchResponse,
    status_code=status.HTTP_200_OK,
)
async def search_project(
    project_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_project_reader)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    request: ProjectSearchRequest,
) -> ProjectSearchResponse:
    results = await search_project_content(
        session,
        project_id,
        request.query,
        file_format=request.format,
        limit=request.limit,
    )
    return ProjectSearchResponse(
        query=request.query,
        format=request.format,
        limit=request.limit,
        items=[
            ProjectSearchItem(
                file_id=result.file_id,
                file_name=result.file_name,
                format=result.format,
                location=result.location,
                excerpt=result.excerpt,
            )
            for result in results
        ],
    )
