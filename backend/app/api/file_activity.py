from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_file_asset_activity_reader
from backend.app.models.enums import WorkspaceRole
from backend.app.schemas.file_activity import FileActivityPageResponse
from backend.app.services.file_activity import InvalidFileActivityCursor, list_file_activity

router = APIRouter(tags=["File Activity"])


@router.get(
    "/{file_asset_id}/activity",
    response_model=FileActivityPageResponse,
    status_code=status.HTTP_200_OK,
)
async def get_file_activity(
    file_asset_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_file_asset_activity_reader)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> FileActivityPageResponse:
    try:
        page = await list_file_activity(session, file_asset_id, limit=limit, cursor=cursor)
    except InvalidFileActivityCursor as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file activity cursor is invalid.",
        ) from error

    return FileActivityPageResponse(
        items=page.items,
        limit=limit,
        next_cursor=page.next_cursor,
    )
