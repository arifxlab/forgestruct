from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.auth import hash_password
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkspaceRole
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from scripts.assign_workspace_owner import assign_workspace_owner
from scripts.provision_platform_operator import provision_platform_operator
from sqlalchemy import delete, func, select


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@pytest.mark.asyncio(loop_scope="module")
async def test_existing_workspace_owner_assignment_is_explicit_and_idempotent() -> None:
    workspace_id = uuid4()
    project_id = uuid4()
    email = f"existing-owner-{uuid4()}@example.test"

    async with AsyncSessionFactory() as session, session.begin():
        workspace = Workspace(id=workspace_id, name=f"Pre-existing workspace {uuid4()}")
        project = Project(
            id=project_id,
            workspace=workspace,
            name=f"Pre-existing project {uuid4()}",
        )
        session.add(project)

    try:
        assigned_email, created_user = await assign_workspace_owner(
            workspace_id,
            email,
            "secure bootstrap password",
        )
        repeated_email, repeated_created_user = await assign_workspace_owner(
            workspace_id,
            email,
            "secure bootstrap password",
        )

        async with AsyncSessionFactory() as session:
            persisted_workspace = await session.get(Workspace, workspace_id)
            persisted_project = await session.get(Project, project_id)
            membership = await session.scalar(
                select(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            user_count = await session.scalar(
                select(func.count()).select_from(User).where(func.lower(User.email) == email)
            )

        assert assigned_email == repeated_email == email
        assert created_user is True
        assert repeated_created_user is False
        assert persisted_workspace is not None
        assert persisted_project is not None
        assert persisted_project.id == project_id
        assert membership is not None
        assert membership.role == WorkspaceRole.OWNER
        assert user_count == 1
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Project).where(Project.id == project_id))
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(func.lower(User.email) == email))


@pytest.mark.asyncio(loop_scope="module")
async def test_existing_user_can_be_assigned_to_an_explicit_workspace() -> None:
    workspace_id = uuid4()
    user_id = uuid4()
    email = f"provisioned-owner-{uuid4()}@example.test"

    async with AsyncSessionFactory() as session, session.begin():
        session.add(Workspace(id=workspace_id, name=f"Existing workspace {uuid4()}"))
        session.add(
            User(
                id=user_id,
                email=email,
                password_hash=hash_password("provisioned account password"),
            )
        )

    try:
        assigned_email, created_user = await assign_workspace_owner(workspace_id, email)

        async with AsyncSessionFactory() as session:
            membership = await session.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.user_id == user_id,
                )
            )

        assert assigned_email == email
        assert created_user is False
        assert membership is not None
        assert membership.role == WorkspaceRole.OWNER
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id == user_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_inactive_user_cannot_be_assigned_workspace_ownership() -> None:
    workspace_id = uuid4()
    user_id = uuid4()
    email = f"inactive-owner-{uuid4()}@example.test"

    async with AsyncSessionFactory() as session, session.begin():
        session.add_all(
            [
                Workspace(id=workspace_id, name=f"Inactive owner workspace {uuid4()}"),
                User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password("inactive owner account password"),
                    is_active=False,
                ),
            ]
        )

    try:
        with pytest.raises(ValueError, match="inactive"):
            await assign_workspace_owner(workspace_id, email)

        async with AsyncSessionFactory() as session:
            user = await session.get(User, user_id)
            membership = await session.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.user_id == user_id,
                )
            )

        assert user is not None
        assert user.is_active is False
        assert membership is None
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id == user_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_inactive_user_cannot_be_granted_platform_operator_privileges() -> None:
    workspace_id = uuid4()
    user_id = uuid4()
    email = f"inactive-operator-{uuid4()}@example.test"

    async with AsyncSessionFactory() as session, session.begin():
        session.add_all(
            [
                Workspace(id=workspace_id, name=f"Inactive operator workspace {uuid4()}"),
                User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password("inactive operator account password"),
                    is_active=False,
                ),
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=WorkspaceRole.MEMBER,
                ),
            ]
        )

    try:
        with pytest.raises(ValueError, match="inactive"):
            await provision_platform_operator(email)

        async with AsyncSessionFactory() as session:
            user = await session.get(User, user_id)
            membership = await session.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.user_id == user_id,
                )
            )

        assert user is not None
        assert user.is_active is False
        assert user.is_platform_operator is False
        assert membership is not None
        assert membership.role == WorkspaceRole.MEMBER
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id == user_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_platform_operator_grant_is_separate_from_workspace_role() -> None:
    workspace_id = uuid4()
    user_id = uuid4()
    email = f"operator-{uuid4()}@example.test"

    async with AsyncSessionFactory() as session, session.begin():
        workspace = Workspace(id=workspace_id, name=f"Operator workspace {uuid4()}")
        user = User(
            id=user_id,
            email=email,
            password_hash=hash_password("existing operator account password"),
        )
        session.add_all(
            [
                workspace,
                user,
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=WorkspaceRole.OWNER,
                ),
            ]
        )

    try:
        granted_email, created_user = await provision_platform_operator(email)
        repeated_email, repeated_created_user = await provision_platform_operator(email)

        async with AsyncSessionFactory() as session:
            persisted_user = await session.get(User, user_id)
            membership = await session.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.user_id == user_id,
                )
            )

        assert granted_email == repeated_email == email
        assert created_user is repeated_created_user is False
        assert persisted_user is not None
        assert persisted_user.is_platform_operator is True
        assert membership is not None
        assert membership.role == WorkspaceRole.OWNER
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id == user_id))
