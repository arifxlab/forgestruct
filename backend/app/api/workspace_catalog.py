from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.authorization import (
    require_workspace_manager,
    require_workspace_reader,
)
from backend.app.db.session import get_db_session
from backend.app.models.enums import WorkspaceRole
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.schemas.catalog import (
    ProjectCreateRequest,
    ProjectListResponse,
    ProjectSummary,
    WorkspaceListResponse,
    WorkspaceSummary,
)
from backend.app.services.catalog import list_user_workspaces, list_workspace_projects

router = APIRouter(tags=["Workspace Catalog"])


@router.get("", response_model=WorkspaceListResponse)
async def list_current_user_workspaces(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceListResponse:
    workspaces = await list_user_workspaces(session, user.id)
    return WorkspaceListResponse(
        items=[
            WorkspaceSummary(id=workspace.id, name=workspace.name, role=role)
            for workspace, role in workspaces
        ]
    )


@router.get("/{workspace_id}/projects", response_model=ProjectListResponse)
async def list_projects_in_workspace(
    workspace_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_workspace_reader)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> ProjectListResponse:
    projects = await list_workspace_projects(session, workspace_id)
    return ProjectListResponse(
        items=[
            ProjectSummary(
                id=project.id,
                workspace_id=project.workspace_id,
                name=project.name,
                description=project.description,
                status=project.status,
                created_at=project.created_at,
                updated_at=project.updated_at,
            )
            for project in projects
        ]
    )


@router.post(
    "/{workspace_id}/projects",
    response_model=ProjectSummary,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace_project(
    workspace_id: UUID,
    request: ProjectCreateRequest,
    _manager_role: Annotated[WorkspaceRole, Depends(require_workspace_manager)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectSummary:
    async with session.begin():
        project = Project(
            workspace_id=workspace_id,
            name=request.name,
            description=request.description,
        )
        session.add(project)
        await session.flush()
        response = ProjectSummary(
            id=project.id,
            workspace_id=project.workspace_id,
            name=project.name,
            description=project.description,
            status=project.status,
            created_at=project.created_at,
            updated_at=project.updated_at,
        )

    return response
