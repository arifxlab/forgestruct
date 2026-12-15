import asyncio
import signal
from collections.abc import AsyncGenerator
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkerState, WorkerType
from backend.app.models.processing_worker import WorkerProcess
from backend.app.services.processing_worker_registry import (
    heartbeat_worker,
    register_worker,
    set_worker_state,
    worker_processes_health,
)
from backend.app.workers import processing as processing_module
from backend.app.workers import registration as registration_module
from sqlalchemy import delete, func, select, update


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_registry_tracks_lifecycle_and_heartbeat() -> None:
    worker_id = str(uuid4())
    try:
        await register_worker(AsyncSessionFactory, worker_id, WorkerType.PROCESSING)
        await set_worker_state(
            AsyncSessionFactory,
            worker_id,
            WorkerState.READY,
        )
        await heartbeat_worker(AsyncSessionFactory, worker_id)

        async with AsyncSessionFactory() as session:
            snapshot = await worker_processes_health(session, stale_after_seconds=45)
            worker = next(item for item in snapshot["workers"] if item["worker_id"] == worker_id)

        assert snapshot["active_worker_count"] >= 1
        assert snapshot["stale_worker_count"] == 0
        assert worker["worker_type"] == WorkerType.PROCESSING.value
        assert worker["state"] == WorkerState.READY.value
        assert worker["is_stale"] is False
        assert worker["heartbeat_age_seconds"] >= 0

        await set_worker_state(
            AsyncSessionFactory,
            worker_id,
            WorkerState.STOPPING,
        )
        await set_worker_state(
            AsyncSessionFactory,
            worker_id,
            WorkerState.STOPPED,
        )
        async with AsyncSessionFactory() as session:
            stopped = await session.scalar(
                select(WorkerProcess).where(WorkerProcess.worker_id == worker_id)
            )
            stopped_snapshot = await worker_processes_health(session, stale_after_seconds=45)

        assert stopped is not None
        assert stopped.state == WorkerState.STOPPED.value
        assert stopped.stopped_at is not None
        assert (
            stopped_snapshot["by_type"][WorkerType.PROCESSING.value]["state_counts"][
                WorkerState.STOPPED.value
            ]
            >= 1
        )
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(delete(WorkerProcess).where(WorkerProcess.worker_id == worker_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_worker_heartbeat_is_reported_stale() -> None:
    worker_id = str(uuid4())
    try:
        await register_worker(AsyncSessionFactory, worker_id, WorkerType.PROCESSING)
        await set_worker_state(
            AsyncSessionFactory,
            worker_id,
            WorkerState.READY,
        )
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(WorkerProcess)
                .where(WorkerProcess.worker_id == worker_id)
                .values(heartbeat_at=func.clock_timestamp() - timedelta(minutes=2))
            )

        async with AsyncSessionFactory() as session:
            snapshot = await worker_processes_health(session, stale_after_seconds=45)
            worker = next(item for item in snapshot["workers"] if item["worker_id"] == worker_id)

        assert worker["is_stale"] is True
        assert snapshot["stale_worker_count"] >= 1
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(delete(WorkerProcess).where(WorkerProcess.worker_id == worker_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_entrypoint_records_graceful_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_uuid = uuid4()
    worker_id = str(worker_uuid)
    monkeypatch.setattr(processing_module, "uuid4", lambda: worker_uuid)
    loop = asyncio.get_running_loop()
    shutdown = loop.call_soon(signal.raise_signal, signal.SIGTERM)
    try:
        await processing_module.run_worker()

        async with AsyncSessionFactory() as session:
            worker = await session.scalar(
                select(WorkerProcess).where(WorkerProcess.worker_id == worker_id)
            )

        assert worker is not None
        assert worker.worker_type == WorkerType.PROCESSING.value
        assert worker.state == WorkerState.STOPPED.value
        assert worker.stopped_at is not None
    finally:
        shutdown.cancel()
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(delete(WorkerProcess).where(WorkerProcess.worker_id == worker_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_registration_worker_entrypoint_records_graceful_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_uuid = uuid4()
    worker_id = str(worker_uuid)
    monkeypatch.setattr(registration_module, "uuid4", lambda: worker_uuid)
    loop = asyncio.get_running_loop()
    shutdown = loop.call_soon(signal.raise_signal, signal.SIGTERM)
    try:
        await registration_module.run_worker()

        async with AsyncSessionFactory() as session:
            worker = await session.scalar(
                select(WorkerProcess).where(WorkerProcess.worker_id == worker_id)
            )

        assert worker is not None
        assert worker.worker_type == WorkerType.REGISTRATION.value
        assert worker.state == WorkerState.STOPPED.value
        assert worker.stopped_at is not None
    finally:
        shutdown.cancel()
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(delete(WorkerProcess).where(WorkerProcess.worker_id == worker_id))
