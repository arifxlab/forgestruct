from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session, get_current_user, normalize_email
from backend.app.core.authorization import require_workspace_manager
from backend.app.db.session import get_db_session
from backend.app.models.enums import SecurityAuditAction, WorkspaceRole
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.security_audit import record_user_action

router = APIRouter(tags=["Workspace Memberships"])


class CreateWorkspaceMembershipRequest(BaseModel):
    email: str = Field(max_length=320)
    role: WorkspaceRole

    @field_validator("email")
    @classmethod
    def normalize_member_email(cls, value: str) -> str:
        return normalize_email(value)


class UpdateWorkspaceMembershipRequest(BaseModel):
    role: WorkspaceRole


class WorkspaceMemberResponse(BaseModel):
    id: UUID
    email: str
    role: WorkspaceRole


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberResponse])
async def list_workspace_members(
    workspace_id: UUID,
    _manager_role: Annotated[WorkspaceRole, Depends(require_workspace_manager)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> list[WorkspaceMemberResponse]:
    rows = await session.execute(
        select(WorkspaceMembership, User.email)
        .join(User, User.id == WorkspaceMembership.user_id)
        .where(WorkspaceMembership.workspace_id == workspace_id)
        .order_by(User.email)
    )
    return [
        WorkspaceMemberResponse(id=membership.id, email=email, role=membership.role)
        for membership, email in rows
    ]


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_workspace_member(
    workspace_id: UUID,
    request: CreateWorkspaceMembershipRequest,
    manager_role: Annotated[WorkspaceRole, Depends(require_workspace_manager)],
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceMemberResponse:
    if manager_role == WorkspaceRole.ADMIN and request.role in {
        WorkspaceRole.ADMIN,
        WorkspaceRole.OWNER,
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to grant this workspace role.",
        )

    async with session.begin():
        user = await session.scalar(select(User).where(User.email == request.email))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )
        existing = await session.scalar(
            select(WorkspaceMembership.id).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.user_id == user.id,
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The user is already a workspace member.",
            )

        membership = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=user.id,
            role=request.role,
        )
        session.add(membership)
        record_user_action(
            session,
            SecurityAuditAction.WORKSPACE_MEMBER_ADDED,
            actor_user_id=actor.id,
            workspace_id=workspace_id,
            target_user_id=user.id,
            new_role=request.role,
        )
        await session.flush()
        response = WorkspaceMemberResponse(
            id=membership.id,
            email=user.email,
            role=membership.role,
        )

    return response


@router.patch(
    "/{workspace_id}/members/{membership_id}",
    response_model=WorkspaceMemberResponse,
)
async def update_workspace_member(
    workspace_id: UUID,
    membership_id: UUID,
    request: UpdateWorkspaceMembershipRequest,
    manager_role: Annotated[WorkspaceRole, Depends(require_workspace_manager)],
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceMemberResponse:
    async with session.begin():
        await session.scalar(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
        )
        membership = await session.scalar(
            select(WorkspaceMembership)
            .where(
                WorkspaceMembership.id == membership_id,
                WorkspaceMembership.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        if membership is None:
            raise HTTPException(status_code=404, detail="Resource not found.")
        if membership.role == WorkspaceRole.OWNER and manager_role != WorkspaceRole.OWNER:
            raise HTTPException(status_code=403, detail="You cannot change an owner role.")
        if manager_role == WorkspaceRole.ADMIN and request.role in {
            WorkspaceRole.ADMIN,
            WorkspaceRole.OWNER,
        }:
            raise HTTPException(status_code=403, detail="You cannot grant this workspace role.")
        if membership.role == WorkspaceRole.OWNER and request.role != WorkspaceRole.OWNER:
            owner_count = await session.scalar(
                select(func.count())
                .select_from(WorkspaceMembership)
                .where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.role == WorkspaceRole.OWNER,
                )
            )
            if owner_count is not None and owner_count <= 1:
                raise HTTPException(status_code=409, detail="A workspace must retain an owner.")
        if membership.role != request.role:
            record_user_action(
                session,
                SecurityAuditAction.WORKSPACE_MEMBER_ROLE_CHANGED,
                actor_user_id=actor.id,
                workspace_id=workspace_id,
                target_user_id=membership.user_id,
                previous_role=membership.role,
                new_role=request.role,
            )
        membership.role = request.role
        user = await session.get(User, membership.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="Resource not found.")
        response = WorkspaceMemberResponse(
            id=membership.id,
            email=user.email,
            role=membership.role,
        )
    return response


@router.delete(
    "/{workspace_id}/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_workspace_member(
    workspace_id: UUID,
    membership_id: UUID,
    manager_role: Annotated[WorkspaceRole, Depends(require_workspace_manager)],
    actor: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    async with session.begin():
        await session.scalar(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
        )
        membership = await session.scalar(
            select(WorkspaceMembership)
            .where(
                WorkspaceMembership.id == membership_id,
                WorkspaceMembership.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        if membership is None:
            raise HTTPException(status_code=404, detail="Resource not found.")
        if membership.role == WorkspaceRole.OWNER:
            if manager_role != WorkspaceRole.OWNER:
                raise HTTPException(status_code=403, detail="You cannot remove a workspace owner.")
            owner_count = await session.scalar(
                select(func.count())
                .select_from(WorkspaceMembership)
                .where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.role == WorkspaceRole.OWNER,
                )
            )
            if owner_count is not None and owner_count <= 1:
                raise HTTPException(status_code=409, detail="A workspace must retain an owner.")
        record_user_action(
            session,
            SecurityAuditAction.WORKSPACE_MEMBER_REMOVED,
            actor_user_id=actor.id,
            workspace_id=workspace_id,
            target_user_id=membership.user_id,
            previous_role=membership.role,
        )
        await session.delete(membership)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
