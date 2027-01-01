from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.processing_operations import ProcessingOperationResponse
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_manager
from backend.app.db.session import get_db_session
from backend.app.models.enums import WorkspaceRole
from backend.app.models.user import User
from backend.app.services.project_deletion import (
    ProjectDeletionError,
    ProjectDeletionIntegrityError,
    ProjectDeletionNotFoundError,
    request_project_deletion,
)

router = APIRouter(tags=["Project Lifecycle"])


@router.delete(
    "/projects/{project_id}",
    response_model=ProcessingOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_project_endpoint(
    project_id: UUID,
    _manager_role: Annotated[WorkspaceRole, Depends(require_project_manager)],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProcessingOperationResponse:
    try:
        operation = await request_project_deletion(session, project_id, actor_user_id=user.id)
    except ProjectDeletionNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        ) from error
    except ProjectDeletionIntegrityError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Project deletion state is inconsistent.",
        ) from error
    except ProjectDeletionError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Project deletion could not be admitted.",
        ) from error
    return ProcessingOperationResponse.model_validate(operation)
