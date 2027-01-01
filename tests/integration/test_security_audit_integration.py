"""The audit trail of authorized security-sensitive changes."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.auth import create_access_token
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.ai_analysis import AIAnalysis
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
from pydantic import SecretStr
from scripts import assign_workspace_owner, bootstrap_owner, create_user
from scripts import provision_platform_operator as operator_script
from sqlalchemy import delete, func, select, text, update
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
        await session.execute(delete(AIAnalysis).where(AIAnalysis.project_id == project.id))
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


async def protected_state(tenant: Tenant) -> tuple[object, ...]:
    """Everything that the protected operations of the API change."""

    async with AsyncSessionFactory() as session:
        project = await session.get_one(Project, tenant.project_id)
        asset = await session.get_one(FileAsset, tenant.file_id)
        members = await session.execute(
            select(WorkspaceMembership.user_id, WorkspaceMembership.role)
            .where(WorkspaceMembership.workspace_id == tenant.workspace_id)
            .order_by(WorkspaceMembership.user_id)
        )
        operations = await session.scalar(
            select(func.count()).where(
                (ProcessingOperation.file_asset_id == tenant.file_id)
                | (ProcessingOperation.project_id == tenant.project_id)
            )
        )
        analyses = await session.scalar(
            select(func.count()).where(AIAnalysis.project_id == tenant.project_id)
        )
        return (
            project.deletion_started_at,
            asset.status,
            asset.storage_key,
            [tuple(row) for row in members],
            operations,
            analyses,
        )


@pytest.fixture
def ai_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings().model_copy(
        update={
            "ai_provider": "gemini",
            "gemini_api_key": SecretStr("deterministic-test-key"),
            "ai_max_daily_requests_per_project": 2,
        }
    )
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)


def ai_request(tenant: Tenant, key: str) -> dict[str, Any]:
    return {
        "method": "POST",
        "url": f"/ai/projects/{tenant.project_id}/ai-analyses",
        "json": {"analysis_type": "file_intelligence", "source_file_ids": [str(tenant.file_id)]},
        "headers": {**headers(tenant.owner), "Idempotency-Key": key},
    }


@pytest.mark.asyncio(loop_scope="module")
async def test_ai_analysis_requests_are_recorded_once_with_their_operation(
    tenant: Tenant, client: AsyncClient, ai_enabled: None
) -> None:
    request_id = str(uuid4())
    first = ai_request(tenant, "first")
    first["headers"]["X-Request-ID"] = request_id
    accepted = await client.request(**first)
    repeated = await client.request(**ai_request(tenant, "first"))
    assert (accepted.status_code, repeated.status_code) == (202, 202)
    assert accepted.json()["id"] == repeated.json()["id"]

    outsider = ai_request(tenant, "outsider")
    outsider["headers"] |= headers(tenant.other)
    unknown_file = ai_request(tenant, "unknown file")
    unknown_file["json"] = {**unknown_file["json"], "source_file_ids": [str(uuid4())]}
    refused = [await client.request(**request) for request in (outsider, unknown_file)]
    assert [response.status_code for response in refused] == [404, 404]
    assert (await client.request(**ai_request(tenant, "second"))).status_code == 202
    assert (await client.request(**ai_request(tenant, "over the limit"))).status_code == 429

    events = await events_of(tenant.workspace_id)
    assert [
        (event.action, event.actor_type, event.actor_user_id, event.project_id, event.file_asset_id)
        for event in events
    ] == [
        (
            SecurityAuditAction.AI_ANALYSIS_REQUESTED,
            SecurityAuditActor.USER,
            tenant.owner.id,
            tenant.project_id,
            tenant.file_id,
        )
    ] * 2
    assert events[0].request_id == request_id
    async with AsyncSessionFactory() as session:
        # PostgreSQL stores in xmin which transaction wrote a row.
        writers = [
            await session.scalar(
                text(f"SELECT xmin::text FROM {table} WHERE id = :id"), {"id": row_id}
            )
            for table, row_id in (
                ("security_audit_events", events[0].id),
                ("ai_analyses", UUID(accepted.json()["id"])),
                ("processing_operations", UUID(accepted.json()["operation_id"])),
            )
        ]
    assert writers[0] is not None
    assert len(set(writers)) == 1


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    ("module", "operation"),
    [
        ("backend.app.services.project_deletion", "delete project"),
        ("backend.app.services.file_deletion", "delete file"),
        ("backend.app.services.ai_analysis", "request AI analysis"),
        ("backend.app.api.workspace_memberships", "add member"),
        ("backend.app.api.workspace_memberships", "change role"),
        ("backend.app.api.workspace_memberships", "remove member"),
    ],
)
async def test_a_change_without_its_event_does_not_happen(
    tenant: Tenant, client: AsyncClient, ai_enabled: None, module: str, operation: str
) -> None:
    owner = headers(tenant.owner)
    members = f"/workspaces/{tenant.workspace_id}/members"
    member = ""
    if operation in {"change role", "remove member"}:
        added = await client.post(
            members, json={"email": tenant.other.email, "role": "member"}, headers=owner
        )
        member = f"{members}/{added.json()['id']}"
    request: dict[str, Any] = {
        "delete project": {"method": "DELETE", "url": f"/projects/{tenant.project_id}"},
        "delete file": {"method": "DELETE", "url": f"/files/{tenant.file_id}"},
        "request AI analysis": ai_request(tenant, "unrecorded"),
        "add member": {
            "method": "POST",
            "url": members,
            "json": {"email": tenant.other.email, "role": "member"},
        },
        "change role": {"method": "PATCH", "url": member, "json": {"role": "admin"}},
        "remove member": {"method": "DELETE", "url": member},
    }[operation]
    request["headers"] = {**owner, **request.get("headers", {})}
    before = await protected_state(tenant)
    events_before = len(await events_of(tenant.workspace_id))

    def broken_record(session: AsyncSession, action: SecurityAuditAction, **_: object) -> None:
        # A user event without a user breaks the constraint of the table.
        session.add(SecurityAuditEvent(action=action, actor_type=SecurityAuditActor.USER))

    with patch(f"{module}.record_user_action", broken_record):
        response = await client.request(**request)

    assert response.status_code == 500
    assert await protected_state(tenant) == before
    assert len(await events_of(tenant.workspace_id)) == events_before

    # The same request works once its event can be written.
    assert (await client.request(**request)).status_code in {200, 201, 202, 204}
    assert await protected_state(tenant) != before
    assert len(await events_of(tenant.workspace_id)) == events_before + 1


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
        # Nobody was named, so nobody is recorded. The events of one run belong together.
        assert {event.actor_user_id for event in events} == {None}
        runs = [event.request_id for event in events]
        assert None not in runs
        assert len(set(runs[:3])) == 1
        assert len(set(runs)) == 4
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await session.execute(delete(User).where(User.id.in_(users.values())))


@pytest.mark.asyncio(loop_scope="module")
async def test_a_script_records_the_person_who_was_named(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMINISTRATION_ACTOR_EMAIL", f" {tenant.operator.email.upper()} ")
    await assign_workspace_owner.assign_workspace_owner(tenant.workspace_id, tenant.other.email)

    (event,) = await events_of(tenant.workspace_id)
    assert event.actor_type == SecurityAuditActor.ADMINISTRATION_SCRIPT
    assert event.actor_user_id == tenant.operator.id
    assert event.target_user_id == tenant.other.id
    assert event.request_id is not None


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("actor", ["unknown", "inactive"])
async def test_a_script_changes_nothing_if_the_named_person_is_not_an_active_user(
    tenant: Tenant, monkeypatch: pytest.MonkeyPatch, actor: str
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(User).where(User.id == tenant.operator.id).values(is_active=actor != "inactive")
        )
    email = tenant.operator.email if actor == "inactive" else "nobody@example.test"
    monkeypatch.setenv("ADMINISTRATION_ACTOR_EMAIL", email)
    monkeypatch.setenv("CREATE_USER_EMAIL", f"never-{uuid4()}@example.test")
    monkeypatch.setenv("CREATE_USER_PASSWORD", "a-long-test-password")
    monkeypatch.setenv("BOOTSTRAP_EMAIL", f"never-{uuid4()}@example.test")
    monkeypatch.setenv("BOOTSTRAP_PASSWORD", "a-long-test-password")
    monkeypatch.setenv("BOOTSTRAP_WORKSPACE_NAME", "Never created")
    before = await protected_state(tenant)

    for run in (
        assign_workspace_owner.assign_workspace_owner(tenant.workspace_id, tenant.other.email),
        operator_script.provision_platform_operator(tenant.other.email),
        create_user.create_user(),
        bootstrap_owner.bootstrap_owner(),
    ):
        with pytest.raises(ValueError, match="does not name an active user"):
            await run

    assert await protected_state(tenant) == before
    assert await events_of(tenant.workspace_id) == []
    async with AsyncSessionFactory() as session:
        other = await session.get_one(User, tenant.other.id)
        assert not other.is_platform_operator
        assert (
            await session.scalar(
                select(func.count()).where(User.email.like("never-%@example.test"))
            )
            == 0
        )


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


@pytest.mark.asyncio
async def test_downgrade_keeps_the_old_rule_and_refuses_named_script_events(
    reconstruction_session: AsyncSession,  # noqa: F811
) -> None:
    engine = reconstruction_session.bind
    assert isinstance(engine, AsyncEngine)
    insert = (
        "INSERT INTO security_audit_events (id, action, actor_type, actor_user_id) "
        "VALUES (gen_random_uuid(), 'user_created', '{}', {})"
    )
    unnamed = text(insert.format("administration_script", "NULL"))
    named = text(insert.format("administration_script", "gen_random_uuid()"))
    user_without_id = text(insert.format("user", "NULL"))
    async with engine.begin() as connection:
        await connection.execute(unnamed)
        await connection.run_sync(_migrate, "downgrade", "f3a9c15d7e20")
    for statement in (named, user_without_id):
        with pytest.raises(DBAPIError, match="user_identified"):
            async with engine.begin() as connection:
                await connection.execute(statement)
    async with engine.begin() as connection:
        await connection.run_sync(_migrate, "upgrade", "a6c2e84b1d35")
        await connection.execute(named)
    with pytest.raises(DBAPIError, match="user_identified"):
        async with engine.begin() as connection:
            await connection.execute(user_without_id)
    async with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="must not be changed"):
            await connection.run_sync(_migrate, "downgrade", "f3a9c15d7e20")
