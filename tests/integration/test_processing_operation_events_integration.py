"""The audit trail of retries and recoveries of processing operations."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.auth import create_access_token
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationActor,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_operation_event import ProcessingOperationEvent
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.services.file_deletion import request_file_deletion
from backend.app.services.file_purge import purge_file_asset
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_events import OperationReasonError
from backend.app.services.processing_operations_admin import (
    OperationNotEligibleError,
    recover_processing_operation,
    retry_failed_processing_operation,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.integration.test_processing_operations_admin_integration import (
    cleanup_processing_fixture,
    create_processing_fixture,
)
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    reconstruction_session,
)

BASE = "/platform/processing-operations"


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


def settings_with(max_attempts: int) -> Settings:
    return get_settings().model_copy(update={"processing_worker_max_attempts": max_attempts})


async def events_of(operation_id: UUID) -> list[ProcessingOperationEvent]:
    async with AsyncSessionFactory() as session:
        return list(
            await session.scalars(
                select(ProcessingOperationEvent)
                .where(ProcessingOperationEvent.operation_id == operation_id)
                .order_by(ProcessingOperationEvent.created_at, ProcessingOperationEvent.id)
            )
        )


async def operation_state(operation_id: UUID) -> tuple[ProcessingOperationStatus, int, int]:
    async with AsyncSessionFactory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        assert operation is not None
        return operation.status, operation.lease_generation, operation.recovery_count


async def add_user(*, is_operator: bool) -> UUID:
    async with AsyncSessionFactory() as session, session.begin():
        user = User(
            email=f"operation-events-{uuid4()}@example.test",
            password_hash="unused-in-integration-test",
            is_platform_operator=is_operator,
        )
        session.add(user)
        await session.flush()
        return user.id


async def remove_users(*user_ids: UUID) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(delete(User).where(User.id.in_(user_ids)))


def authorization(user_id: UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user_id, get_settings())}"}


@pytest.mark.asyncio(loop_scope="module")
async def test_manual_retry_records_who_when_why_and_what_changed() -> None:
    ids = await create_processing_fixture(status=ProcessingOperationStatus.FAILED, attempt_count=1)
    actor = uuid4()
    started = datetime.now(UTC) - timedelta(minutes=1)
    try:
        async with AsyncSessionFactory() as session:
            await retry_failed_processing_operation(
                session,
                ids[3],
                actor_user_id=actor,
                reason="  parser fixed  ",
                settings=settings_with(3),
            )

        (event,) = await events_of(ids[3])
        assert event.action == ProcessingOperationEventAction.RETRY_REQUESTED
        assert event.actor_type == ProcessingOperationActor.OPERATOR
        assert event.actor_user_id == actor
        assert event.operation_type == ProcessingOperationType.PDF_EXTRACTION
        assert (event.project_id, event.file_asset_id) == (ids[1], ids[2])
        assert event.previous_status == ProcessingOperationStatus.FAILED
        assert event.new_status == ProcessingOperationStatus.RETRY_WAIT
        assert (event.previous_lease_generation, event.new_lease_generation) == (0, 1)
        assert event.attempt_count == 1
        assert event.reason == "parser fixed"
        assert started < event.created_at < datetime.now(UTC) + timedelta(minutes=1)
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    ("max_attempts", "new_status"),
    [
        (3, ProcessingOperationStatus.RETRY_WAIT),
        (1, ProcessingOperationStatus.NEEDS_ATTENTION),
    ],
)
async def test_manual_recovery_records_the_fenced_lease(
    max_attempts: int, new_status: ProcessingOperationStatus
) -> None:
    ids = await create_processing_fixture()
    actor = uuid4()
    try:
        async with AsyncSessionFactory() as session:
            await recover_processing_operation(
                session,
                ids[3],
                actor_user_id=actor,
                reason="checked by an operator",
                settings=settings_with(max_attempts),
            )

        (event,) = await events_of(ids[3])
        assert event.action == ProcessingOperationEventAction.RECOVERY_REQUESTED
        assert event.actor_type == ProcessingOperationActor.OPERATOR
        assert event.actor_user_id == actor
        assert event.previous_status == ProcessingOperationStatus.PROCESSING
        assert event.new_status == new_status
        assert event.previous_lease_owner == "admin-integration-worker"
        assert (event.previous_lease_generation, event.new_lease_generation) == (3, 4)
        assert event.reason == "checked by an operator"
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("max_attempts", [3, 1])
async def test_automatic_recovery_is_recorded_as_the_system(max_attempts: int) -> None:
    ids = await create_processing_fixture()
    exhausted = max_attempts == 1
    try:
        async with AsyncSessionFactory() as session:
            claim = await claim_next_processing_operation(
                session,
                worker_id="automatic-worker",
                lease_seconds=60,
                settings=settings_with(max_attempts),
            )
        assert (claim is None) is exhausted

        (event,) = await events_of(ids[3])
        assert event.actor_type == ProcessingOperationActor.SYSTEM
        assert event.actor_user_id is None
        assert event.previous_status == ProcessingOperationStatus.PROCESSING
        assert event.previous_lease_owner == "admin-integration-worker"
        assert (event.previous_lease_generation, event.new_lease_generation) == (3, 4)
        assert event.reason
        if exhausted:
            assert event.action == ProcessingOperationEventAction.ATTEMPTS_EXHAUSTED
            assert event.new_status == ProcessingOperationStatus.NEEDS_ATTENTION
            assert event.error_code == "PROCESSING_ATTEMPTS_EXHAUSTED"
        else:
            assert event.action == ProcessingOperationEventAction.LEASE_RECLAIMED
            assert event.new_status == ProcessingOperationStatus.PROCESSING
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("action", ["retry", "recover"])
@pytest.mark.parametrize("reason", [None, "", " \t\n\u00a0", "x" * 501])
async def test_service_refuses_a_manual_action_without_a_usable_reason(
    action: str, reason: str | None
) -> None:
    ids = await create_processing_fixture(
        **(
            {"status": ProcessingOperationStatus.FAILED, "attempt_count": 1}
            if action == "retry"
            else {}
        )
    )
    perform = (
        retry_failed_processing_operation if action == "retry" else recover_processing_operation
    )
    before = await operation_state(ids[3])
    try:
        async with AsyncSessionFactory() as session:
            with pytest.raises(OperationReasonError):
                await perform(
                    session,
                    ids[3],
                    actor_user_id=uuid4(),
                    reason=reason,  # type: ignore[arg-type]
                    settings=settings_with(3),
                )
        assert await operation_state(ids[3]) == before
        assert await events_of(ids[3]) == []
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("action", ["retry", "recover"])
async def test_api_refuses_a_manual_action_without_a_usable_reason(action: str) -> None:
    operator_id = await add_user(is_operator=True)
    ids = await create_processing_fixture(
        **(
            {"status": ProcessingOperationStatus.FAILED, "attempt_count": 1}
            if action == "retry"
            else {}
        )
    )
    before = await operation_state(ids[3])
    url = f"{BASE}/{ids[3]}/{action}"
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = authorization(operator_id)
            assert (await client.post(url, headers=headers)).status_code == 422
            for body in (
                {},
                {"reason": None},
                {"reason": ""},
                {"reason": " \t\n\u00a0"},
                {"reason": "\x1f"},
                {"reason": "x" * 501},
            ):
                refused = await client.post(url, json=body, headers=headers)
                assert refused.status_code == 422, body
            assert await operation_state(ids[3]) == before
            assert await events_of(ids[3]) == []

            accepted = await client.post(url, json={"reason": "x" * 500}, headers=headers)
            assert accepted.status_code == 200
        (event,) = await events_of(ids[3])
        assert event.reason == "x" * 500
        assert event.actor_user_id == operator_id
    finally:
        await cleanup_processing_fixture(ids)
        await remove_users(operator_id)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("reason", ["NULL", "''", "E' \\t\\n'"])
async def test_database_refuses_an_operator_event_without_a_reason(reason: str) -> None:
    async with AsyncSessionFactory() as session:
        with pytest.raises(IntegrityError, match="operator_reason_present"):
            await session.execute(
                text(
                    "INSERT INTO processing_operation_events (id, operation_id, operation_type, "
                    "actor_type, actor_user_id, action, previous_status, new_status, "
                    "previous_lease_generation, new_lease_generation, attempt_count, reason) "
                    "VALUES (gen_random_uuid(), gen_random_uuid(), 'pdf_extraction', 'operator', "
                    "gen_random_uuid(), 'retry_requested', 'failed', 'retry_wait', 1, 2, 1, "
                    f"{reason})"
                )
            )


@pytest.mark.asyncio(loop_scope="module")
async def test_ordinary_claim_and_refused_actions_leave_no_event() -> None:
    ids = await create_processing_fixture(status=ProcessingOperationStatus.PENDING, attempt_count=0)
    try:
        async with AsyncSessionFactory() as session:
            with pytest.raises(OperationNotEligibleError):
                await retry_failed_processing_operation(
                    session, ids[3], actor_user_id=uuid4(), reason="checked by an operator"
                )
        async with AsyncSessionFactory() as session:
            claim = await claim_next_processing_operation(
                session, worker_id="first-worker", lease_seconds=60, settings=settings_with(3)
            )
        assert claim is not None and claim.operation_id == ids[3]
        async with AsyncSessionFactory() as session:
            with pytest.raises(OperationNotEligibleError):
                await recover_processing_operation(
                    session, ids[3], actor_user_id=uuid4(), reason="checked by an operator"
                )
        assert await events_of(ids[3]) == []
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_failed_transaction_keeps_neither_the_change_nor_the_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = await create_processing_fixture()
    before = await operation_state(ids[3])
    try:
        async with AsyncSessionFactory() as session:
            flush = session.flush

            async def flush_then_fail() -> None:
                await flush()
                written = await session.scalar(
                    select(ProcessingOperationEvent.id).where(
                        ProcessingOperationEvent.operation_id == ids[3]
                    )
                )
                assert written is not None
                raise RuntimeError("connection lost before commit")

            monkeypatch.setattr(session, "flush", flush_then_fail)
            with pytest.raises(RuntimeError, match="connection lost"):
                await recover_processing_operation(
                    session, ids[3], actor_user_id=uuid4(), reason="checked by an operator"
                )

        assert await operation_state(ids[3]) == before
        assert await events_of(ids[3]) == []
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_operation_does_not_change_when_its_event_cannot_be_written() -> None:
    ids = await create_processing_fixture()
    before = await operation_state(ids[3])
    try:
        async with AsyncSessionFactory() as session:
            # An operator event without a user breaks the constraint of the event table.
            with pytest.raises(IntegrityError):
                await recover_processing_operation(
                    session,
                    ids[3],
                    actor_user_id=None,  # type: ignore[arg-type]
                    reason="checked by an operator",
                )
        assert await operation_state(ids[3]) == before
        assert await events_of(ids[3]) == []
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_recoveries_leave_one_event() -> None:
    ids = await create_processing_fixture()
    actors = [uuid4(), uuid4()]

    async def recover(actor: UUID) -> UUID | None:
        async with AsyncSessionFactory() as session:
            try:
                await recover_processing_operation(
                    session,
                    ids[3],
                    actor_user_id=actor,
                    reason="checked by an operator",
                    settings=settings_with(3),
                )
            except OperationNotEligibleError:
                return None
            return actor

    try:
        outcomes = await asyncio.gather(*(recover(actor) for actor in actors))
        (winner,) = [actor for actor in outcomes if actor is not None]
        (event,) = await events_of(ids[3])
        assert event.actor_user_id == winner
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE processing_operation_events SET reason = 'rewritten' WHERE operation_id = :id",
        "DELETE FROM processing_operation_events WHERE operation_id = :id",
        "TRUNCATE processing_operation_events",
    ],
)
async def test_database_refuses_to_change_the_history(statement: str) -> None:
    ids = await create_processing_fixture()
    try:
        async with AsyncSessionFactory() as session:
            await recover_processing_operation(
                session, ids[3], actor_user_id=uuid4(), reason="original"
            )
        async with AsyncSessionFactory() as session:
            with pytest.raises(DBAPIError, match="append-only"):
                await session.execute(text(statement), {"id": ids[3]} if ":id" in statement else {})
        (event,) = await events_of(ids[3])
        assert event.reason == "original"
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_history_outlives_the_operation_file_project_and_user(tmp_path: Path) -> None:
    operator_id = await add_user(is_operator=True)
    reader_id = await add_user(is_operator=True)
    ids = await create_processing_fixture(status=ProcessingOperationStatus.FAILED, attempt_count=1)
    workspace_id, project_id, asset_id, operation_id = ids
    purge_id: UUID | None = None
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
        }
    )
    try:
        async with AsyncSessionFactory() as session, session.begin():
            storage_key = str(uuid4())
            asset = await session.get(FileAsset, asset_id)
            assert asset is not None
            asset.storage_key = storage_key
            session.add(
                StorageWriteIntent(
                    backend="local",
                    object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    object_key=storage_key,
                    file_asset_id=asset_id,
                    state=StorageWriteIntentState.PUBLISHED,
                )
            )
        async with AsyncSessionFactory() as session:
            await retry_failed_processing_operation(
                session, operation_id, actor_user_id=operator_id, reason="one more try"
            )
        recorded = await events_of(operation_id)

        async with AsyncSessionFactory() as session:
            purge_id = (await request_file_deletion(session, asset_id)).id
            await session.commit()
        async with AsyncSessionFactory() as session:
            claim = await claim_next_processing_operation(
                session, worker_id="purge-worker", lease_seconds=60, settings=settings
            )
        assert claim is not None and claim.operation_id == purge_id
        await purge_file_asset(claim, AsyncSessionFactory, settings)
        async with AsyncSessionFactory() as session:
            assert await session.get(ProcessingOperation, operation_id) is None

        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(FileAsset)
                .where(FileAsset.id == asset_id)
                .values(
                    status=FileAssetStatus.AVAILABLE,
                    deletion_operation_id=None,
                    deleted_at=None,
                    original_filename="removed.pdf",
                    original_extension=".pdf",
                    declared_media_type="application/pdf",
                    size_bytes=1,
                    sha256="a" * 64,
                    storage_backend="local",
                    storage_key=str(uuid4()),
                )
            )
        await cleanup_processing_fixture((workspace_id, project_id, asset_id, purge_id))
        await remove_users(operator_id)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                f"{BASE}/events",
                params={"project_id": str(project_id)},
                headers=authorization(reader_id),
            )
        assert response.status_code == 200
        (item,) = response.json()["items"]
        assert item["id"] == str(recorded[0].id)
        assert item["operation_id"] == str(operation_id)
        assert item["actor_user_id"] == str(operator_id)
        assert item["reason"] == "one more try"
    finally:
        await remove_users(operator_id, reader_id)


@pytest.mark.asyncio(loop_scope="module")
async def test_api_attributes_actions_to_the_signed_in_operator() -> None:
    operator_id = await add_user(is_operator=True)
    regular_id = await add_user(is_operator=False)
    failed = await create_processing_fixture(
        status=ProcessingOperationStatus.FAILED, attempt_count=1
    )
    expired = await create_processing_fixture()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = authorization(operator_id)
            too_long = await client.post(
                f"{BASE}/{failed[3]}/retry", json={"reason": "x" * 501}, headers=headers
            )
            assert too_long.status_code == 422
            retried = await client.post(
                f"{BASE}/{failed[3]}/retry",
                # A caller cannot name somebody else.
                json={"reason": "confirmed by support", "actor_user_id": str(regular_id)},
                headers=headers,
            )
            assert retried.status_code == 200
            recovered = await client.post(
                f"{BASE}/{expired[3]}/recover",
                json={"reason": "  worker host was replaced\n"},
                headers=headers,
            )
            assert recovered.status_code == 200

            listed = await client.get(
                f"{BASE}/events", params={"operation_id": str(failed[3])}, headers=headers
            )
            assert listed.status_code == 200
            assert listed.json()["total"] == 1
            (event,) = listed.json()["items"]
            assert event["action"] == "retry_requested"
            assert event["actor_type"] == "operator"
            assert event["actor_user_id"] == str(operator_id)
            assert event["reason"] == "confirmed by support"
            (recovery,) = await events_of(expired[3])
            assert recovery.actor_user_id == operator_id
            assert recovery.reason == "worker host was replaced"

            first = await client.get(f"{BASE}/events", params={"limit": 1}, headers=headers)
            assert [item["operation_id"] for item in first.json()["items"]] == [str(expired[3])]
            assert first.json()["total"] >= 2

            assert (await client.get(f"{BASE}/events")).status_code == 401
            denied = await client.get(f"{BASE}/events", headers=authorization(regular_id))
            assert denied.status_code == 403
    finally:
        await cleanup_processing_fixture(failed)
        await cleanup_processing_fixture(expired)
        await remove_users(operator_id, regular_id)


def migrate(sync_connection: Connection, direction: str, revision: str) -> None:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["connection"] = sync_connection
    getattr(command, direction)(config, revision)


INSERT_SYSTEM_EVENT = text(
    "INSERT INTO processing_operation_events (id, operation_id, operation_type, "
    "actor_type, action, previous_status, new_status, previous_lease_generation, "
    "new_lease_generation, attempt_count) VALUES (gen_random_uuid(), "
    "gen_random_uuid(), 'file_purge', 'system', 'lease_reclaimed', 'processing', "
    "'processing', 1, 2, 2)"
)


@pytest.mark.asyncio
async def test_downgrade_refuses_to_drop_recorded_events(
    reconstruction_session: AsyncSession,  # noqa: F811
) -> None:
    engine = reconstruction_session.bind
    assert isinstance(engine, AsyncEngine)
    async with engine.begin() as connection:
        await connection.run_sync(migrate, "downgrade", "a7d3f05b91ce")
        await connection.run_sync(migrate, "upgrade", "b6e2c94d1f70")
        await connection.execute(INSERT_SYSTEM_EVENT)
    async with engine.connect() as connection:
        with pytest.raises(RuntimeError, match="Refusing to drop"):
            await connection.run_sync(migrate, "downgrade", "a7d3f05b91ce")


@pytest.mark.asyncio
async def test_downgrade_waits_for_an_event_that_is_being_written(
    reconstruction_session: AsyncSession,  # noqa: F811
) -> None:
    engine = reconstruction_session.bind
    assert isinstance(engine, AsyncEngine)
    async with engine.begin() as connection:
        await connection.run_sync(migrate, "downgrade", "a7d3f05b91ce")
        await connection.run_sync(migrate, "upgrade", "b6e2c94d1f70")

    async def downgrade() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(migrate, "downgrade", "a7d3f05b91ce")

    async with engine.connect() as writer:
        await writer.execute(INSERT_SYSTEM_EVENT)
        downgrading = asyncio.ensure_future(downgrade())
        try:
            async with asyncio.timeout(60), engine.connect() as observer:
                while not await observer.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted "
                        "AND relation = 'processing_operation_events'::regclass)"
                    )
                ):
                    assert not downgrading.done()
                    await asyncio.sleep(0.05)
            await writer.commit()
            with pytest.raises(RuntimeError, match="Refusing to drop"):
                await downgrading
        finally:
            downgrading.cancel()

    async with engine.connect() as connection:
        kept = await connection.scalar(text("SELECT count(*) FROM processing_operation_events"))
    assert kept == 1
