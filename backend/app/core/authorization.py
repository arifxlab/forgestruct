from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import (
    get_auth_db_session,
    get_current_user,
    release_auth_connection,
)
from backend.app.core.request_context import set_log_context
from backend.app.core.security_events import log_security_event
from backend.app.models.enums import FileAssetStatus, ProjectStatus, WorkspaceRole
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace_membership import WorkspaceMembership


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found.",
    )


def _not_visible() -> HTTPException:
    """Answer like a missing resource, but record that this user may not see it, if it exists."""

    log_security_event("authorization_denied", outcome="not_visible")
    return _not_found()


def _forbidden() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to perform this action.",
    )


def _check_read(role: WorkspaceRole) -> None:
    if role not in {
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
        WorkspaceRole.MEMBER,
        WorkspaceRole.VIEWER,
    }:
        raise _forbidden()


def _check_write(role: WorkspaceRole) -> None:
    if role == WorkspaceRole.VIEWER:
        raise _forbidden()


async def _project_role(
    project_id: UUID,
    user: User,
    session: AsyncSession,
) -> tuple[UUID, WorkspaceRole, ProjectStatus]:
    row = (
        await session.execute(
            select(Project.workspace_id, WorkspaceMembership.role, Project.status)
            .join(
                WorkspaceMembership,
                WorkspaceMembership.workspace_id == Project.workspace_id,
            )
            .where(Project.id == project_id, WorkspaceMembership.user_id == user.id)
        )
    ).one_or_none()
    await release_auth_connection(session)
    if row is None:
        raise _not_visible()
    workspace_id, role, project_status = row
    set_log_context(workspace_id=str(workspace_id), project_id=str(project_id))
    return workspace_id, role, project_status


async def require_project_reader(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, role, project_status = await _project_role(project_id, user, session)
    _check_read(role)
    if project_status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
        raise _not_found()
    return role


async def require_project_writer(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, role, project_status = await _project_role(project_id, user, session)
    _check_write(role)
    if project_status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
        raise _not_found()
    return role


async def require_project_manager(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    row = (
        await session.execute(
            select(Project.workspace_id, WorkspaceMembership.role)
            .join(
                WorkspaceMembership,
                WorkspaceMembership.workspace_id == Project.workspace_id,
            )
            .where(Project.id == project_id, WorkspaceMembership.user_id == user.id)
        )
    ).one_or_none()
    await release_auth_connection(session)
    if row is None:
        raise _not_visible()
    workspace_id, role = row
    set_log_context(workspace_id=str(workspace_id), project_id=str(project_id))
    if role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
        raise _forbidden()
    return role


async def require_workspace_reader(
    workspace_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    role = await session.scalar(
        select(WorkspaceMembership.role).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
    )
    await release_auth_connection(session)
    if role is None:
        raise _not_visible()
    set_log_context(workspace_id=str(workspace_id))
    _check_read(role)
    return role


async def _asset_role(
    file_asset_id: UUID,
    user: User,
    session: AsyncSession,
) -> tuple[UUID, UUID, WorkspaceRole, FileAssetStatus, ProjectStatus]:
    row = (
        await session.execute(
            select(
                FileAsset.project_id,
                Project.workspace_id,
                WorkspaceMembership.role,
                FileAsset.status,
                Project.status,
            )
            .join(Project, Project.id == FileAsset.project_id)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Project.workspace_id)
            .where(FileAsset.id == file_asset_id, WorkspaceMembership.user_id == user.id)
        )
    ).one_or_none()
    await release_auth_connection(session)
    if row is None:
        raise _not_visible()
    project_id, workspace_id, role, asset_status, project_status = row
    set_log_context(
        workspace_id=str(workspace_id),
        project_id=str(project_id),
        file_asset_id=str(file_asset_id),
    )
    return project_id, workspace_id, role, asset_status, project_status


async def require_file_asset_reader(
    file_asset_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, _, role, asset_status, project_status = await _asset_role(file_asset_id, user, session)
    _check_read(role)
    if asset_status == FileAssetStatus.DELETED or project_status in {
        ProjectStatus.DELETING,
        ProjectStatus.DELETED,
    }:
        raise _not_found()
    return role


async def require_file_asset_activity_reader(
    file_asset_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    """Authorize file activity without exposing tombstoned content."""

    _, _, role, _asset_status, _project_status = await _asset_role(file_asset_id, user, session)
    _check_read(role)
    return role


async def require_file_asset_writer(
    file_asset_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, _, role, _asset_status, project_status = await _asset_role(file_asset_id, user, session)
    _check_write(role)
    if project_status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
        raise _not_found()
    return role


async def require_processing_operation_reader(
    operation_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    row = (
        await session.execute(
            select(
                ProcessingOperation.file_asset_id,
                func.coalesce(ProcessingOperation.project_id, FileAsset.project_id),
                Project.workspace_id,
                WorkspaceMembership.role,
            )
            .outerjoin(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
            .join(
                Project,
                Project.id
                == func.coalesce(
                    ProcessingOperation.project_id,
                    FileAsset.project_id,
                ),
            )
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Project.workspace_id)
            .where(
                ProcessingOperation.id == operation_id,
                WorkspaceMembership.user_id == user.id,
            )
        )
    ).one_or_none()
    await release_auth_connection(session)
    if row is None:
        raise _not_visible()
    file_asset_id, project_id, workspace_id, role = row
    set_log_context(
        workspace_id=str(workspace_id),
        project_id=str(project_id),
        file_asset_id=str(file_asset_id),
        operation_id=str(operation_id),
    )
    _check_read(role)
    return role


async def require_workspace_manager(
    workspace_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    role = await session.scalar(
        select(WorkspaceMembership.role).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
    )
    await release_auth_connection(session)
    if role is None:
        raise _not_visible()
    set_log_context(workspace_id=str(workspace_id))
    if role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
        raise _forbidden()
    return role


async def require_platform_operator(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if not user.is_platform_operator:
        raise _forbidden()
    return user
