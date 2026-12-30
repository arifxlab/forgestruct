"""Recovery of an operation whose attempts were all used up while storage was full."""

import asyncio
import errno
from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core import disk_capacity
from backend.app.core.auth import create_access_token
from backend.app.core.config import Settings
from backend.app.core.disk_capacity import VolumeSpace
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import (
    ProcessingOperationActor,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    WorkerState,
    WorkerType,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_operation_event import ProcessingOperationEvent
from backend.app.models.processing_worker import WorkerProcess
from backend.app.models.user import User
from backend.app.services import processing_operations_admin
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_lease import (
    ProcessingLeaseLostError,
    renew_processing_lease,
)
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.processing_operations_admin import (
    OperationActionResult,
    OperationNotEligibleError,
    retry_failed_processing_operation,
)
from backend.app.services.processing_worker_registry import (
    heartbeat_worker,
    register_worker,
    set_worker_state,
)
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update
from tests.integration.test_processing_operation_worker_failure_integration import (
    StoredPdfOperation,
    build_pdf_with_marker,
    cleanup_stored_pdf_operation,
    create_stored_pdf_operation,
    processing_settings,
)

OPERATOR = uuid4()


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@pytest_asyncio.fixture(loop_scope="module")
async def stored(tmp_path: Path) -> AsyncGenerator[StoredPdfOperation, None]:
    operation = await create_stored_pdf_operation(
        build_pdf_with_marker("persistently full"),
        storage_root=tmp_path / "storage",
        staging_root=tmp_path / "staging",
    )
    yield operation
    await cleanup_stored_pdf_operation(operation)


@pytest_asyncio.fixture(loop_scope="module")
async def worker_id() -> AsyncGenerator[str, None]:
    """A live worker that has not reported its free space yet."""

    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(delete(WorkerProcess))
    worker_id = str(uuid4())
    await register_worker(AsyncSessionFactory, worker_id, WorkerType.PROCESSING)
    await set_worker_state(AsyncSessionFactory, worker_id, WorkerState.READY)
    yield worker_id
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(delete(WorkerProcess))


@contextmanager
def full_disk(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def fill_disk(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(LocalStorageBackend, "copy_to", fill_disk)
        patch.setattr(
            disk_capacity,
            "measure_volume",
            lambda _path: VolumeSpace(total_bytes=100, free_bytes=0),
        )
        yield


async def _exhaust(worker: ProcessingOperationWorker, operation_id: UUID) -> None:
    """Let every automatic attempt meet the full disk."""

    for expected in (
        ProcessingExecutionOutcome.RETRY_WAIT,
        ProcessingExecutionOutcome.NEEDS_ATTENTION,
    ):
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(
                    ProcessingOperation.id == operation_id,
                    ProcessingOperation.status == ProcessingOperationStatus.RETRY_WAIT,
                )
                .values(next_attempt_at=func.clock_timestamp())
            )
        result = await worker.run_once()
        assert result is not None
        assert result.outcome == expected


async def _retry(operation_id: UUID, settings: Settings) -> OperationActionResult:
    async with AsyncSessionFactory() as session:
        return await retry_failed_processing_operation(
            session,
            operation_id,
            actor_user_id=OPERATOR,
            reason="volume extended",
            settings=settings,
        )


async def _state(operation_id: UUID) -> tuple[ProcessingOperation, list[ProcessingOperationEvent]]:
    async with AsyncSessionFactory() as session:
        operation = await session.get_one(ProcessingOperation, operation_id)
        events = await session.scalars(
            select(ProcessingOperationEvent)
            .where(
                ProcessingOperationEvent.operation_id == operation_id,
                ProcessingOperationEvent.actor_type == ProcessingOperationActor.OPERATOR,
            )
            .order_by(ProcessingOperationEvent.created_at)
        )
        return operation, list(events)


async def _set(operation_id: UUID, **values: object) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation_id)
            .values(**values)
        )


@pytest.mark.asyncio(loop_scope="module")
async def test_an_operator_recovers_it_once_storage_has_space_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stored: StoredPdfOperation, worker_id: str
) -> None:
    settings = processing_settings(tmp_path / "storage")
    worker = ProcessingOperationWorker(AsyncSessionFactory, settings, worker_id=worker_id)
    with full_disk(monkeypatch):
        await _exhaust(worker, stored.operation_id)
        assert await worker.run_once() is None

        # The volume is still full, whatever the workers say.
        await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
        with pytest.raises(OperationNotEligibleError, match="still has too little free space"):
            await _retry(stored.operation_id, settings)

    for report in (None, False):
        await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=report)
        with pytest.raises(OperationNotEligibleError, match="No processing worker"):
            await _retry(stored.operation_id, settings)
    exhausted, events = await _state(stored.operation_id)
    assert exhausted.status == ProcessingOperationStatus.NEEDS_ATTENTION
    assert exhausted.attempt_count == 2
    assert exhausted.last_error_code == "STORAGE_CAPACITY_UNAVAILABLE"
    assert events == []

    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
    result = await _retry(stored.operation_id, settings)
    scheduled, events = await _state(stored.operation_id)
    assert result.status == scheduled.status == ProcessingOperationStatus.RETRY_WAIT
    assert scheduled.attempt_count == 0
    assert scheduled.lease_generation == exhausted.lease_generation + 1
    (event,) = events
    assert event.action == ProcessingOperationEventAction.RETRY_REQUESTED
    assert (event.previous_status, event.new_status) == (
        ProcessingOperationStatus.NEEDS_ATTENTION,
        ProcessingOperationStatus.RETRY_WAIT,
    )
    assert event.actor_user_id == OPERATOR
    assert event.reason == "volume extended"
    assert event.attempt_count == 2
    assert event.error_code == "STORAGE_CAPACITY_UNAVAILABLE"

    completed = await worker.run_once()
    assert completed is not None
    assert completed.outcome == ProcessingExecutionOutcome.COMPLETED
    assert await worker.run_once() is None
    with pytest.raises(OperationNotEligibleError):
        await _retry(stored.operation_id, settings)


@pytest.mark.asyncio(loop_scope="module")
async def test_storage_that_fills_up_again_uses_up_the_new_attempts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stored: StoredPdfOperation, worker_id: str
) -> None:
    settings = processing_settings(tmp_path / "storage")
    worker = ProcessingOperationWorker(AsyncSessionFactory, settings, worker_id=worker_id)
    with full_disk(monkeypatch):
        await _exhaust(worker, stored.operation_id)
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
    await _retry(stored.operation_id, settings)

    with full_disk(monkeypatch):
        await _exhaust(worker, stored.operation_id)
    await _retry(stored.operation_id, settings)

    completed = await worker.run_once()
    assert completed is not None
    assert completed.outcome == ProcessingExecutionOutcome.COMPLETED
    _, events = await _state(stored.operation_id)
    assert [event.attempt_count for event in events] == [2, 2]


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_retries_schedule_it_once_and_an_old_claim_stays_fenced(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stored: StoredPdfOperation, worker_id: str
) -> None:
    settings = processing_settings(tmp_path / "storage")
    async with AsyncSessionFactory() as session:
        old_claim = await claim_next_processing_operation(
            session, worker_id="paused-worker", lease_seconds=60, settings=settings
        )
    assert old_claim is not None
    assert old_claim.operation_id == stored.operation_id
    await _set(
        stored.operation_id,
        status=ProcessingOperationStatus.NEEDS_ATTENTION,
        attempt_count=2,
        lease_owner=None,
        lease_expires_at=None,
        last_error_code="STORAGE_CAPACITY_UNAVAILABLE",
    )
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)

    results = await asyncio.gather(
        *(_retry(stored.operation_id, settings) for _ in range(5)), return_exceptions=True
    )
    assert sum(isinstance(result, OperationActionResult) for result in results) == 1
    assert sum(isinstance(result, OperationNotEligibleError) for result in results) == 4
    assert len((await _state(stored.operation_id))[1]) == 1

    async def claim(owner: str) -> object:
        async with AsyncSessionFactory() as session:
            return await claim_next_processing_operation(
                session, worker_id=owner, lease_seconds=60, settings=settings
            )

    claims = [
        item for item in await asyncio.gather(*(claim(f"worker-{i}") for i in range(4))) if item
    ]
    assert len(claims) == 1
    # The old worker had the same attempt number, so only the generation tells them apart.
    assert old_claim.attempt_count == (await _state(stored.operation_id))[0].attempt_count == 1
    async with AsyncSessionFactory() as session:
        with pytest.raises(ProcessingLeaseLostError):
            await renew_processing_lease(session, old_claim, lease_seconds=60)


@pytest.mark.asyncio(loop_scope="module")
async def test_a_failure_to_record_the_retry_leaves_the_operation_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stored: StoredPdfOperation, worker_id: str
) -> None:
    settings = processing_settings(tmp_path / "storage")
    await _set(
        stored.operation_id,
        status=ProcessingOperationStatus.NEEDS_ATTENTION,
        attempt_count=2,
        last_error_code="STORAGE_CAPACITY_UNAVAILABLE",
    )
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
    before, _ = await _state(stored.operation_id)

    def broken_record(*_args: object, **_options: object) -> None:
        raise RuntimeError("the event could not be written")

    monkeypatch.setattr(
        processing_operations_admin, "record_processing_operation_event", broken_record
    )
    with pytest.raises(RuntimeError, match="could not be written"):
        await _retry(stored.operation_id, settings)

    after, events = await _state(stored.operation_id)
    assert (after.status, after.attempt_count, after.lease_generation) == (
        before.status,
        before.attempt_count,
        before.lease_generation,
    )
    assert events == []


@pytest.mark.asyncio(loop_scope="module")
async def test_other_states_and_workers_without_a_fresh_report_are_refused(
    tmp_path: Path, stored: StoredPdfOperation, worker_id: str
) -> None:
    settings = processing_settings(tmp_path / "storage")
    await _set(
        stored.operation_id,
        status=ProcessingOperationStatus.NEEDS_ATTENTION,
        attempt_count=2,
        last_error_code="PDF_EXTRACTION_FAILED",
    )
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
    with pytest.raises(OperationNotEligibleError, match="Only failed operations"):
        await _retry(stored.operation_id, settings)

    await _set(stored.operation_id, last_error_code="STORAGE_CAPACITY_UNAVAILABLE")
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(WorkerProcess).values(
                heartbeat_at=func.clock_timestamp()
                - timedelta(seconds=settings.worker_stale_after_seconds + 5)
            )
        )
    with pytest.raises(OperationNotEligibleError, match="No processing worker"):
        await _retry(stored.operation_id, settings)

    # One of two live workers without space is enough to refuse.
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=True)
    second = str(uuid4())
    await register_worker(AsyncSessionFactory, second, WorkerType.PROCESSING)
    await set_worker_state(AsyncSessionFactory, second, WorkerState.READY)
    await heartbeat_worker(AsyncSessionFactory, second, has_free_space=False)
    with pytest.raises(OperationNotEligibleError, match="No processing worker"):
        await _retry(stored.operation_id, settings)

    await set_worker_state(AsyncSessionFactory, second, WorkerState.STOPPED)
    assert (await _retry(stored.operation_id, settings)).outcome == "retry_scheduled"


@pytest.mark.asyncio(loop_scope="module")
async def test_only_a_platform_operator_can_use_the_endpoint(
    stored: StoredPdfOperation, worker_id: str
) -> None:
    await _set(
        stored.operation_id,
        status=ProcessingOperationStatus.NEEDS_ATTENTION,
        attempt_count=2,
        last_error_code="STORAGE_CAPACITY_UNAVAILABLE",
    )
    await heartbeat_worker(AsyncSessionFactory, worker_id, has_free_space=False)
    users = [
        User(
            id=uuid4(),
            email=f"{uuid4()}@example.test",
            password_hash="unused",
            is_platform_operator=is_operator,
        )
        for is_operator in (False, True)
    ]
    async with AsyncSessionFactory() as session, session.begin():
        session.add_all(users)
    ids = [user.id for user in users]
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            member, operator = [
                await client.post(
                    f"/platform/processing-operations/{stored.operation_id}/retry",
                    headers={"Authorization": f"Bearer {create_access_token(user_id)}"},
                    json={"reason": "volume extended"},
                )
                for user_id in ids
            ]
        assert member.status_code == 403
        assert operator.status_code == 409
        assert "too little free space" in operator.text
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(delete(User).where(User.id.in_(ids)))
