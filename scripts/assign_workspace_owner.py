"""Assign a provisioned or newly created user as owner of an explicit workspace."""

import asyncio
import os
from uuid import UUID

from backend.app.core.auth import hash_password, normalize_email
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import SecurityAuditAction, WorkspaceRole
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.security_audit import begin_administration, record_administration
from sqlalchemy import func, select


async def assign_workspace_owner(
    workspace_id: UUID,
    email: str,
    password: str | None = None,
) -> tuple[str, bool]:
    normalized_email = normalize_email(email)

    async with AsyncSessionFactory() as session, session.begin():
        run = await begin_administration(session, os.environ.get("ADMINISTRATION_ACTOR_EMAIL"))
        workspace = await session.scalar(
            select(Workspace).where(Workspace.id == workspace_id).with_for_update()
        )
        if workspace is None:
            raise ValueError("The specified workspace does not exist.")

        user = await session.scalar(
            select(User).where(func.lower(User.email) == normalized_email).with_for_update()
        )
        created_user = False
        if user is None:
            if not password:
                raise ValueError("A password is required when provisioning a new user.")
            password_hash = await asyncio.to_thread(hash_password, password)
            user = User(email=normalized_email, password_hash=password_hash, is_active=True)
            session.add(user)
            await session.flush()
            record_administration(
                session, run, SecurityAuditAction.USER_CREATED, target_user_id=user.id
            )
            created_user = True

        if not user.is_active:
            raise ValueError("The inactive user cannot be assigned workspace ownership.")

        membership = await session.scalar(
            select(WorkspaceMembership)
            .where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.user_id == user.id,
            )
            .with_for_update()
        )
        if membership is None:
            record_administration(
                session,
                run,
                SecurityAuditAction.WORKSPACE_MEMBER_ADDED,
                workspace_id=workspace_id,
                target_user_id=user.id,
                new_role=WorkspaceRole.OWNER,
            )
            session.add(
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=user.id,
                    role=WorkspaceRole.OWNER,
                )
            )
        elif membership.role != WorkspaceRole.OWNER:
            record_administration(
                session,
                run,
                SecurityAuditAction.WORKSPACE_MEMBER_ROLE_CHANGED,
                workspace_id=workspace_id,
                target_user_id=user.id,
                previous_role=membership.role,
                new_role=WorkspaceRole.OWNER,
            )
            membership.role = WorkspaceRole.OWNER

    return normalized_email, created_user


async def main() -> None:
    try:
        workspace_id = UUID(os.environ["OWNER_WORKSPACE_ID"])
        email = os.environ["OWNER_EMAIL"]
        password = os.environ.get("OWNER_PASSWORD")
        normalized_email, created_user = await assign_workspace_owner(
            workspace_id,
            email,
            password,
        )
        action = "Provisioned and assigned" if created_user else "Assigned"
        print(f"{action} {normalized_email} as owner of workspace {workspace_id}.")
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
