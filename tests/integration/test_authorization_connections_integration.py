import asyncio
import inspect
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core import authorization
from backend.app.core.auth import create_access_token, get_auth_db_session, get_current_user
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from fastapi.security import HTTPAuthorizationCredentials
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_AUTHORIZATION_CHECKS = [
    check
    for name, check in inspect.getmembers(authorization, inspect.iscoroutinefunction)
    if name.startswith("require_")
]


@dataclass(frozen=True)
class Member:
    user_id: UUID
    workspace_id: UUID
    project_id: UUID


@pytest_asyncio.fixture
async def single_connection_sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions sharing a pool with one connection, so holding two at once cannot work."""

    engine = create_async_engine(
        get_settings().database_url.get_secret_value(),
        pool_size=1,
        max_overflow=0,
        pool_timeout=2,
    )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def member(
    single_connection_sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[Member]:
    created = Member(user_id=uuid4(), workspace_id=uuid4(), project_id=uuid4())
    async with single_connection_sessions() as session, session.begin():
        session.add_all(
            [
                User(
                    id=created.user_id,
                    email=f"pool-{created.user_id}@example.test",
                    password_hash="unused",
                    is_platform_operator=True,
                ),
                Workspace(id=created.workspace_id, name="Connection pool workspace"),
            ]
        )
        await session.flush()
        session.add_all(
            [
                WorkspaceMembership(
                    workspace_id=created.workspace_id,
                    user_id=created.user_id,
                    role=WorkspaceRole.OWNER,
                ),
                Project(
                    id=created.project_id,
                    workspace_id=created.workspace_id,
                    name="Connection pool project",
                ),
            ]
        )
    try:
        yield created
    finally:
        async with single_connection_sessions() as session, session.begin():
            await session.execute(delete(Project).where(Project.id == created.project_id))
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.user_id == created.user_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == created.workspace_id))
            await session.execute(delete(User).where(User.id == created.user_id))


@pytest.mark.asyncio
async def test_concurrent_requests_complete_when_the_pool_has_one_connection(
    single_connection_sessions: async_sessionmaker[AsyncSession],
    member: Member,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with single_connection_sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db_session, override_session)
    monkeypatch.setitem(app.dependency_overrides, get_auth_db_session, override_session)

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"Authorization": f"Bearer {create_access_token(member.user_id)}"},
    ) as client:
        responses = await asyncio.gather(
            *[
                client.get(f"/projects/{member.project_id}/reconstruction-projects")
                for _ in range(5)
            ]
        )

    assert [response.status_code for response in responses] == [200] * 5


@pytest.mark.asyncio
async def test_authentication_releases_its_connection(
    single_connection_sessions: async_sessionmaker[AsyncSession], member: Member
) -> None:
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials=create_access_token(member.user_id)
    )
    async with single_connection_sessions() as session:
        user = await get_current_user(credentials, session, get_settings())

        assert not session.in_transaction()
        assert user.id == member.user_id


@pytest.mark.asyncio
@pytest.mark.parametrize("check", _AUTHORIZATION_CHECKS, ids=lambda check: check.__name__)
async def test_authorization_check_releases_its_connection(
    check: Callable[..., object], db_session: AsyncSession
) -> None:
    user = User(
        id=uuid4(),
        email=f"pool-{uuid4()}@example.test",
        password_hash="unused",
        is_platform_operator=True,
    )
    workspace = Workspace(id=uuid4(), name="Connection release workspace")
    project = Project(id=uuid4(), workspace_id=workspace.id, name="Connection release project")
    asset = FileAsset(
        id=uuid4(),
        project_id=project.id,
        original_filename="source.txt",
        storage_backend="local",
        storage_key=f"assets/{uuid4()}",
        size_bytes=1,
        sha256=sha256(b"x").hexdigest(),
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        id=uuid4(),
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.TXT_EXTRACTION,
        status=ProcessingOperationStatus.PENDING,
    )
    for rows in (
        [user, workspace],
        [
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
            ),
            project,
        ],
        [asset],
        [operation],
    ):
        db_session.add_all(rows)
        await db_session.flush()
    await db_session.commit()

    available = {
        "user": user,
        "session": db_session,
        "workspace_id": workspace.id,
        "project_id": project.id,
        "file_asset_id": asset.id,
        "operation_id": operation.id,
    }
    arguments = {name: available[name] for name in inspect.signature(check).parameters}

    await check(**arguments)  # type: ignore[misc]

    assert not db_session.in_transaction()
