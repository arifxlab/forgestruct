"""Create the initial ForgeStruct owner user and workspace from environment values."""

import asyncio
import os

from backend.app.core.auth import hash_password, normalize_email
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkspaceRole
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership


async def bootstrap_owner() -> tuple[str, str]:
    email = normalize_email(os.environ["BOOTSTRAP_EMAIL"])
    password = os.environ["BOOTSTRAP_PASSWORD"]
    workspace_name = os.environ["BOOTSTRAP_WORKSPACE_NAME"].strip()
    if not workspace_name:
        raise ValueError("BOOTSTRAP_WORKSPACE_NAME cannot be empty.")
    password_hash = await asyncio.to_thread(hash_password, password)

    async with AsyncSessionFactory() as session, session.begin():
        user = User(email=email, password_hash=password_hash)
        workspace = Workspace(name=workspace_name)
        membership = WorkspaceMembership(
            workspace=workspace,
            user=user,
            role=WorkspaceRole.OWNER,
        )
        session.add_all([user, workspace, membership])

    return email, workspace_name


async def main() -> None:
    try:
        email, workspace_name = await bootstrap_owner()
        print(f"Created owner account {email} and workspace {workspace_name}.")
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
