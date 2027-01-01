"""PostgreSQL-backed liveness and readiness records for processing workers."""

from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.models.enums import (
    FileRegistrationStatus,
    ProcessingOperationStatus,
    WorkerState,
    WorkerType,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_worker import WorkerProcess

WORKER_HISTORY_RETENTION_DAYS = 30
WORKER_DIAGNOSTIC_LIMIT = 50
ACTIVE_WORKER_STATES = (
    WorkerState.STARTING.value,
    WorkerState.READY.value,
    WorkerState.STOPPING.value,
)


class WorkerRegistryError(RuntimeError):
    """Raised when a worker's liveness record cannot be maintained."""


async def register_worker(
    session_factory: async_sessionmaker[AsyncSession],
    worker_id: str,
    worker_type: WorkerType,
) -> None:
    """Create a starting worker record and prune expired diagnostic history."""

    async with session_factory() as session, session.begin():
        now = await session.scalar(select(func.clock_timestamp()))
        if now is None:
            raise WorkerRegistryError("Database clock returned no worker timestamp.")
        await session.execute(
            delete(WorkerProcess).where(
                WorkerProcess.heartbeat_at < now - timedelta(days=WORKER_HISTORY_RETENTION_DAYS)
            )
        )
        session.add(
            WorkerProcess(
                worker_id=worker_id,
                worker_type=worker_type.value,
                state=WorkerState.STARTING.value,
                started_at=now,
                heartbeat_at=now,
            )
        )


async def set_worker_state(
    session_factory: async_sessionmaker[AsyncSession],
    worker_id: str,
    state: WorkerState,
) -> None:
    """Persist a worker lifecycle transition using the database clock."""

    async with session_factory() as session, session.begin():
        result = await session.execute(
            update(WorkerProcess)
            .where(WorkerProcess.worker_id == worker_id)
            .values(
                state=state.value,
                heartbeat_at=func.clock_timestamp(),
                stopped_at=func.clock_timestamp() if state == WorkerState.STOPPED else None,
            )
            .returning(WorkerProcess.worker_id)
        )
        if result.scalar_one_or_none() is None:
            raise WorkerRegistryError("Worker lifecycle record was not found.")


async def heartbeat_worker(
    session_factory: async_sessionmaker[AsyncSession],
    worker_id: str,
    *,
    state: WorkerState | None = None,
    has_free_space: bool | None = None,
) -> None:
    """Refresh a live worker heartbeat, optionally recording shutdown progress."""

    values: dict[str, Any] = {
        "heartbeat_at": func.clock_timestamp(),
        "has_free_space": has_free_space,
    }
    if state is not None:
        values["state"] = state.value
        values["stopped_at"] = func.clock_timestamp() if state == WorkerState.STOPPED else None

    async with session_factory() as session, session.begin():
        result = await session.execute(
            update(WorkerProcess)
            .where(
                WorkerProcess.worker_id == worker_id,
                WorkerProcess.state != WorkerState.STOPPED.value,
            )
            .values(**values)
            .returning(WorkerProcess.worker_id)
        )
        if result.scalar_one_or_none() is None:
            raise WorkerRegistryError("Live worker heartbeat record was not found.")


async def processing_workers_have_free_space(
    session: AsyncSession, *, stale_after_seconds: int
) -> bool:
    """Tell whether there are live processing workers and all of them reported free space.

    Any of them can claim an operation, so one without space is enough to say no.
    """

    reports = await session.scalars(
        select(WorkerProcess.has_free_space).where(
            WorkerProcess.worker_type == WorkerType.PROCESSING.value,
            WorkerProcess.state == WorkerState.READY.value,
            WorkerProcess.heartbeat_at
            >= func.clock_timestamp() - timedelta(seconds=stale_after_seconds),
        )
    )
    found = reports.all()
    return bool(found) and all(report is True for report in found)


async def worker_processes_health(
    session: AsyncSession,
    *,
    stale_after_seconds: int,
) -> dict[str, Any]:
    """Return bounded liveness and active-lease diagnostics for both worker types."""

    now = await session.scalar(select(func.clock_timestamp()))
    if now is None:
        raise WorkerRegistryError("Database clock returned no worker timestamp.")
    stale_before = now - timedelta(seconds=stale_after_seconds)
    history_since = now - timedelta(days=WORKER_HISTORY_RETENTION_DAYS)

    status_rows = await session.execute(
        select(WorkerProcess.worker_type, WorkerProcess.state, func.count())
        .group_by(
            WorkerProcess.worker_type,
            WorkerProcess.state,
        )
        .where(WorkerProcess.heartbeat_at >= history_since)
    )
    state_counts = {state.value: 0 for state in WorkerState}
    by_type: dict[str, dict[str, Any]] = {
        worker_type.value: {
            "active_worker_count": 0,
            "stale_worker_count": 0,
            "state_counts": {state.value: 0 for state in WorkerState},
        }
        for worker_type in WorkerType
    }
    for worker_type, state, count in status_rows:
        state_counts[state] += int(count)
        by_type[worker_type]["state_counts"][state] += int(count)

    for worker_type in WorkerType:
        worker_type_counts = by_type[worker_type.value]
        worker_type_counts["active_worker_count"] = int(
            await session.scalar(
                select(func.count()).where(
                    WorkerProcess.worker_type == worker_type.value,
                    WorkerProcess.state == WorkerState.READY.value,
                    WorkerProcess.heartbeat_at >= stale_before,
                )
            )
            or 0
        )
        worker_type_counts["stale_worker_count"] = int(
            await session.scalar(
                select(func.count()).where(
                    WorkerProcess.worker_type == worker_type.value,
                    WorkerProcess.state.in_(ACTIVE_WORKER_STATES),
                    WorkerProcess.heartbeat_at >= history_since,
                    WorkerProcess.heartbeat_at < stale_before,
                )
            )
            or 0
        )

    active_operation_counts: dict[str, int] = {}
    processing_operations = await session.execute(
        select(ProcessingOperation.lease_owner, func.count())
        .where(
            ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
            ProcessingOperation.lease_expires_at > now,
        )
        .group_by(ProcessingOperation.lease_owner)
    )
    registration_operations = await session.execute(
        select(FileRegistrationOperation.lease_owner, func.count())
        .where(
            FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING,
            FileRegistrationOperation.lease_expires_at > now,
        )
        .group_by(FileRegistrationOperation.lease_owner)
    )
    for owner, count in (*processing_operations, *registration_operations):
        if owner is not None:
            active_operation_counts[owner] = active_operation_counts.get(owner, 0) + int(count)

    worker_rows = await session.execute(
        select(
            WorkerProcess.worker_id,
            WorkerProcess.worker_type,
            WorkerProcess.state,
            WorkerProcess.started_at,
            WorkerProcess.heartbeat_at,
            WorkerProcess.stopped_at,
            WorkerProcess.has_free_space,
        )
        .where(WorkerProcess.heartbeat_at >= history_since)
        .order_by(WorkerProcess.heartbeat_at.desc(), WorkerProcess.worker_id)
        .limit(WORKER_DIAGNOSTIC_LIMIT)
    )
    workers = []
    for (
        worker_id,
        worker_type,
        state,
        started_at,
        heartbeat_at,
        stopped_at,
        has_free_space,
    ) in worker_rows:
        is_stale = state in ACTIVE_WORKER_STATES and heartbeat_at < stale_before
        workers.append(
            {
                "worker_id": worker_id,
                "worker_type": worker_type,
                "state": state,
                "started_at": started_at,
                "heartbeat_at": heartbeat_at,
                "stopped_at": stopped_at,
                "heartbeat_age_seconds": round(max(0.0, (now - heartbeat_at).total_seconds()), 3),
                "is_stale": is_stale,
                "has_free_space": has_free_space,
                "active_operation_count": active_operation_counts.get(worker_id, 0),
            }
        )

    return {
        "active_worker_count": sum(counts["active_worker_count"] for counts in by_type.values()),
        "stale_worker_count": sum(counts["stale_worker_count"] for counts in by_type.values()),
        "state_counts": state_counts,
        "by_type": by_type,
        "workers": workers,
    }
