"""Provision the fixed synthetic owner used by the isolated browser E2E suite."""

from __future__ import annotations

import asyncio
import os
import re
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

_EXPECTED_EMAIL = "browser-e2e@example.test"
_EXPECTED_WORKSPACE_NAME = "Browser E2E Workspace"
_EXPECTED_SECOND_EMAIL = "browser-e2e-isolated@example.test"
_EXPECTED_SECOND_WORKSPACE_NAME = "Browser E2E Isolated Workspace"
_EXPECTED_PASSWORD = re.compile(r"[0-9a-f]{64}\Z")


def validate_browser_e2e_target(
    app_env: str,
    database_url: str,
    email: str,
    password: str,
    workspace_name: str,
    second_email: str,
    second_password: str,
) -> None:
    try:
        database = make_url(database_url)
    except (ArgumentError, TypeError, ValueError) as error:
        raise RuntimeError(
            "Browser E2E account provisioning requires its isolated test database."
        ) from error

    if database.host is None or database.database is None:
        raise RuntimeError("Browser E2E account provisioning requires its isolated test database.")

    if (
        app_env != "testing"
        or database.drivername != "postgresql+asyncpg"
        or database.host != "postgres"
        or database.database != "forgestruct_browser_e2e"
        or email != _EXPECTED_EMAIL
        or _EXPECTED_PASSWORD.fullmatch(password) is None
        or workspace_name != _EXPECTED_WORKSPACE_NAME
        or second_email != _EXPECTED_SECOND_EMAIL
        or _EXPECTED_PASSWORD.fullmatch(second_password) is None
        or second_password == password
    ):
        raise RuntimeError(
            "Browser E2E account provisioning is restricted to synthetic isolated test data."
        )


async def provision_browser_e2e_account() -> None:
    from backend.app.core.auth import hash_password
    from backend.app.core.config import get_settings
    from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
    from backend.app.models.enums import WorkspaceRole
    from backend.app.models.user import User
    from backend.app.models.workspace import Workspace
    from backend.app.models.workspace_membership import WorkspaceMembership

    settings = get_settings()
    email = os.environ["BROWSER_E2E_EMAIL"]
    password = os.environ["BROWSER_E2E_PASSWORD"]
    workspace_name = os.environ["BROWSER_E2E_WORKSPACE_NAME"]
    second_email = os.environ["BROWSER_E2E_SECOND_EMAIL"]
    second_password = os.environ["BROWSER_E2E_SECOND_PASSWORD"]
    validate_browser_e2e_target(
        settings.app_env,
        settings.database_url.get_secret_value(),
        email,
        password,
        workspace_name,
        second_email,
        second_password,
    )

    user_id = uuid5(NAMESPACE_URL, f"forgestruct-browser-e2e:user:{email}")
    workspace_id = uuid5(NAMESPACE_URL, f"forgestruct-browser-e2e:workspace:{email}")
    second_user_id = uuid5(NAMESPACE_URL, f"forgestruct-browser-e2e:user:{second_email}")
    second_workspace_id = uuid5(
        NAMESPACE_URL,
        f"forgestruct-browser-e2e:workspace:{second_email}",
    )
    password_hash = await asyncio.to_thread(hash_password, password)
    second_password_hash = await asyncio.to_thread(hash_password, second_password)
    try:
        async with AsyncSessionFactory() as session, session.begin():
            user = User(id=user_id, email=email, password_hash=password_hash)
            workspace = Workspace(id=workspace_id, name=workspace_name)
            membership = WorkspaceMembership(
                workspace=workspace,
                user=user,
                role=WorkspaceRole.OWNER,
            )
            second_user = User(
                id=second_user_id,
                email=second_email,
                password_hash=second_password_hash,
            )
            second_workspace = Workspace(
                id=second_workspace_id,
                name=_EXPECTED_SECOND_WORKSPACE_NAME,
            )
            second_membership = WorkspaceMembership(
                workspace=second_workspace,
                user=second_user,
                role=WorkspaceRole.OWNER,
            )
            session.add_all(
                [
                    user,
                    workspace,
                    membership,
                    second_user,
                    second_workspace,
                    second_membership,
                ]
            )
    finally:
        await dispose_database_engine()


async def main() -> None:
    await provision_browser_e2e_account()
    print("Provisioned synthetic browser E2E owners in the isolated test database.")


if __name__ == "__main__":
    asyncio.run(main())
