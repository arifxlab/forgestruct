"""The audit trail of authorized security-sensitive changes."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.auth import create_access_token
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    SecurityAuditAction,
    SecurityAuditActor,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.security_audit_event import SecurityAuditEvent
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from httpx import ASGITransport, AsyncClient
from scripts import assign_workspace_owner, bootstrap_owner, create_user
from scripts import provision_platform_operator as operator_script
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    reconstruction_session,
)

EVENTS = "/platform/security/audit-events"


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@dataclass
class Tenant:
    owner: User
    other: User
    operator: User
    workspace_id: UUID
    project_id: UUID
    file_id: UUID


def headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


@pytest_asyncio.fixture(loop_scope="module")
async def tenant() -> AsyncGenerator[Tenant, None]:
    owner, other, operator = (
        User(id=uuid4(), email=f"{name}-{uuid4()}@example.test", password_hash="unused")
        for name in ("owner", "other", "operator")
    )
    operator.is_platform_operator = True
    workspace = Workspace(id=uuid4(), name="Audited")
    project = Project(id=uuid4(), workspace_id=workspace.id, name="Audited")
    storage_key = str(uuid4())
    asset = FileAsset(
        id=uuid4(),
        project_id=project.id,
        original_filename="private-name.txt",
        size_bytes=1,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    async with AsyncSessionFactory() as session, session.begin():
        session.add_all([owner, other, operator, workspace])
        await session.flush()
        session.add_all(
            [
                WorkspaceMembership(
                    workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.OWNER
                ),
                project,
            ]
        )
        await session.flush()
        session.add(asset)
        await session.flush()
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind="persistent_storage",
                object_key=storage_key,
                file_asset_id=asset.id,
                state="published",
            )
        )
    yield Tenant(owner, other, operator, workspace.id, project.id, asset.id)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            delete(StorageWriteIntent).where(StorageWriteIntent.object_key == storage_key)
        )
        await session.execute(
            update(FileAsset)
            .where(FileAsset.id == asset.id)
            .values(
                status=FileAssetStatus.AVAILABLE,
                deletion_operation_id=None,
                deleted_at=None,
                original_filename="removed.txt",
                size_bytes=1,
                sha256="a" * 64,
                storage_backend="local",
                storage_key=storage_key,
            )
        )
        await session.execute(
            delete(ProcessingOperation).where(
                (ProcessingOperation.file_asset_id == asset.id)
                | (ProcessingOperation.project_id == project.id)
            )
        )
        await session.execute(delete(FileAsset).where(FileAsset.id == asset.id))
        await session.execute(delete(Project).where(Project.id == project.id))
        await session.execute(
            delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace.id)
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace.id))
        await session.execute(delete(User).where(User.id.in_([owner.id, other.id, operator.id])))


@pytest_asyncio.fixture(loop_scope="module")
async def client() -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def events_of(workspace_id: UUID) -> list[SecurityAuditEvent]:
    async with AsyncSessionFactory() as session:
        events = await session.scalars(
            select(SecurityAuditEvent)
            .where(SecurityAuditEvent.workspace_id == workspace_id)
            .order_by(SecurityAuditEvent.created_at)
        )
        return list(events)


@pytest.mark.asyncio(loop_scope="module")
async def test_membership_changes_are_attributed_and_refused_ones_are_not_recorded(
    tenant: Tenant, client: AsyncClient
) -> None:
    members = f"/workspaces/{tenant.workspace_id}/members"
    owner = headers(tenant.owner)
    request_id = str(uuid4())
    added = await client.post(
        members,
        json={"email": tenant.other.email, "role": "member"},
        headers={**owner, "X-Request-ID": request_id},
    )
    assert added.status_code == 201
    member = f"{members}/{added.json()['id']}"
    denied = await client.patch(member, json={"role": "owner"}, headers=headers(tenant.other))
    assert denied.status_code == 403
    duplicate = await client.post(
        members, json={"email": tenant.other.email, "role": "admin"}, headers=owner
    )
    assert duplicate.status_code == 409
    # The second request changes nothing, so it is not a change of role.
    for _ in range(2):
        changed = await client.patch(member, json={"role": "admin"}, headers=owner)
        assert changed.status_code == 200
    assert (await client.delete(member, headers=owner)).status_code == 204

    events = await events_of(tenant.workspace_id)
    assert [(event.action, event.previous_role, event.new_role) for event in events] == [
        (SecurityAuditAction.WORKSPACE_MEMBER_ADDED, None, WorkspaceRole.MEMBER),
        (
            SecurityAuditAction.WORKSPACE_MEMBER_ROLE_CHANGED,
            WorkspaceRole.MEMBER,
            WorkspaceRole.ADMIN,
        ),
        (SecurityAuditAction.WORKSPACE_MEMBER_REMOVED, WorkspaceRole.ADMIN, None),
    ]
    assert {event.actor_user_id for event in events} == {tenant.owner.id}
    assert {event.target_user_id for event in events} == {tenant.other.id}
    assert events[0].request_id == request_id


@pytest.mark.asyncio(loop_scope="module")
async def test_deletions_are_recorded_once_with_who_asked(
    tenant: Tenant, client: AsyncClient
) -> None:
    owner = headers(tenant.owner)
    hidden = await client.delete(f"/files/{tenant.file_id}", headers=headers(tenant.other))
    assert hidden.status_code == 404
    for _ in range(2):
        deleted = await client.delete(f"/files/{tenant.file_id}", headers=owner)
        assert deleted.status_code == 202
    for _ in range(2):
        deleted = await client.delete(f"/projects/{tenant.project_id}", headers=owner)
        assert deleted.status_code in {202, 404}

    events = await events_of(tenant.workspace_id)
    assert [(event.action, event.project_id, event.file_asset_id) for event in events] == [
        (SecurityAuditAction.FILE_DELETION_REQUESTED, tenant.project_id, tenant.file_id),
        (SecurityAuditAction.PROJECT_DELETION_REQUESTED, tenant.project_id, None),
    ]
    assert {event.actor_user_id for event in events} == {tenant.owner.id}


@pytest.mark.asyncio(loop_scope="module")
async def test_a_change_without_its_event_does_not_happen(
    tenant: Tenant, client: AsyncClient
) -> None:
    def broken_record(session: AsyncSession, action: SecurityAuditAction, **_: object) -> None:
        # A user event without a user breaks the constraint of the table.
        session.add(SecurityAuditEvent(action=action, actor_type=SecurityAuditActor.USER))

    with patch("backend.app.services.project_deletion.record_user_action", broken_record):
        response = await client.delete(
            f"/projects/{tenant.project_id}", headers=headers(tenant.owner)
        )

    assert response.status_code == 500
    async with AsyncSessionFactory() as session:
        project = await session.get(Project, tenant.project_id)
        assert project is not None and project.deletion_started_at is None
    assert await events_of(tenant.workspace_id) == []


@pytest.mark.asyncio(loop_scope="module")
async def test_only_a_platform_operator_reads_the_trail(
    tenant: Tenant, client: AsyncClient
) -> None:
    await client.delete(f"/files/{tenant.file_id}", headers=headers(tenant.owner))

    assert (await client.get(EVENTS)).status_code == 401
    assert (await client.get(EVENTS, headers=headers(tenant.owner))).status_code == 403
    response = await client.get(
        EVENTS,
        params={
            "workspace_id": str(tenant.workspace_id),
            "action": "file_deletion_requested",
            "actor_user_id": str(tenant.owner.id),
        },
        headers=headers(tenant.operator),
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1
    (item,) = response.json()["items"]
    assert item["file_asset_id"] == str(tenant.file_id)
    assert item["actor_type"] == "user"
    assert "private-name" not in response.text
    assert tenant.owner.email not in response.text


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE security_audit_events SET actor_user_id = gen_random_uuid()",
        "DELETE FROM security_audit_events",
        "TRUNCATE security_audit_events",
    ],
)
async def test_database_refuses_to_change_the_trail(
    tenant: Tenant, client: AsyncClient, statement: str
) -> None:
    await client.delete(f"/files/{tenant.file_id}", headers=headers(tenant.owner))

    async with AsyncSessionFactory() as session:
        with pytest.raises(DBAPIError, match="append-only"):
            await session.execute(text(statement))
    assert len(await events_of(tenant.workspace_id)) == 1


@pytest.mark.asyncio(loop_scope="module")
async def test_administration_scripts_are_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    owner_email, member_email, operator_email = (
        f"{name}-{uuid4()}@example.test" for name in ("first", "second", "third")
    )
    password = "a-long-test-password"
    monkeypatch.setenv("BOOTSTRAP_EMAIL", owner_email)
    monkeypatch.setenv("BOOTSTRAP_PASSWORD", password)
    monkeypatch.setenv("BOOTSTRAP_WORKSPACE_NAME", f"Scripted {uuid4()}")
    monkeypatch.setenv("CREATE_USER_EMAIL", member_email)
    monkeypatch.setenv("CREATE_USER_PASSWORD", password)
    _, workspace_name = await bootstrap_owner.bootstrap_owner()
    await create_user.create_user()
    async with AsyncSessionFactory() as session:
        workspace_id = await session.scalar(
            select(Workspace.id).where(Workspace.name == workspace_name)
        )
        assert workspace_id is not None
    for _ in range(2):
        await assign_workspace_owner.assign_workspace_owner(workspace_id, member_email)
        await operator_script.provision_platform_operator(operator_email, password)

    async with AsyncSessionFactory() as session:
        users = {
            email: user_id
            for email, user_id in await session.execute(
                select(User.email, User.id).where(
                    User.email.in_([owner_email, member_email, operator_email])
                )
            )
        }
        events = (
            await session.scalars(
                select(SecurityAuditEvent)
                .where(
                    SecurityAuditEvent.target_user_id.in_(users.values())
                    | (SecurityAuditEvent.workspace_id == workspace_id)
                )
                .order_by(SecurityAuditEvent.created_at)
            )
        ).all()
    try:
        assert {(event.action.value, event.target_user_id) for event in events} == {
            ("user_created", users[owner_email]),
            ("workspace_created", None),
            ("workspace_member_added", users[owner_email]),
            ("user_created", users[member_email]),
            ("workspace_member_added", users[member_email]),
            ("user_created", users[operator_email]),
            ("platform_operator_granted", users[operator_email]),
        }
        assert len(events) == 7
        assert {event.actor_type for event in events} == {SecurityAuditActor.ADMINISTRATION_SCRIPT}
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id.in_(users.values())))


def _migrate(connection: Connection, direction: str, revision: str) -> None:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["connection"] = connection
    getattr(command, direction)(config, revision)


@pytest.mark.asyncio
async def test_migration_reverses_while_empty_and_never_drops_events(
    reconstruction_session: AsyncSession,  # noqa: F811
) -> None:
    engine = reconstruction_session.bind
    assert isinstance(engine, AsyncEngine)
    async with engine.begin() as connection:
        await connection.run_sync(_migrate, "downgrade", "d3a81f5c2e47")
        await connection.run_sync(_migrate, "upgrade", "e8b47d2c6a19")
        await connection.execute(
            text(
                "INSERT INTO security_audit_events (id, action, actor_type) "
                "VALUES (gen_random_uuid(), 'user_created', 'administration_script')"
            )
        )
    async with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="Refusing to drop"):
            await connection.run_sync(_migrate, "downgrade", "d3a81f5c2e47")
