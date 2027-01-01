"""Metrics must show unfinished work however old it is."""

import re
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.auth import create_access_token
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import (
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkerState,
    WorkerType,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_worker import WorkerProcess
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.services.operation_backlog_metrics import (
    OperationBacklog,
    measure_operation_backlog,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

MAX_ATTEMPTS = 8
STALE_AFTER_SECONDS = 45
DAY = 86400
# Older than any row another test may have left in the shared test database.
AGE = timedelta(days=400)


async def database_now(session: AsyncSession) -> datetime:
    now = await session.scalar(select(func.clock_timestamp()))
    assert now is not None
    return now


async def make_project(session: AsyncSession) -> Project:
    project = Project(workspace=Workspace(name=f"Backlog {uuid4()}"), name=f"Backlog {uuid4()}")
    session.add(project)
    await session.flush()
    return project


async def add_operation(
    session: AsyncSession,
    worker_type: WorkerType,
    project: Project,
    *,
    status: str,
    created_at: datetime,
    lease_owner: str | None = None,
    lease_expires_at: datetime | None = None,
    next_attempt_at: datetime | None = None,
    started_at: datetime | None = None,
    attempt_count: int = 0,
    last_error_code: str | None = None,
    updated_at: datetime | None = None,
) -> None:
    common = {
        "id": uuid4(),
        "project_id": project.id,
        "attempt_count": attempt_count,
        "lease_owner": lease_owner,
        "lease_expires_at": lease_expires_at,
        "next_attempt_at": next_attempt_at,
        "last_attempt_started_at": started_at,
        "last_error_code": last_error_code,
        "created_at": created_at,
        "updated_at": updated_at or created_at,
    }
    if worker_type is WorkerType.PROCESSING:
        session.add(
            ProcessingOperation(
                **common,
                operation_type=ProcessingOperationType.PROJECT_PURGE,
                operation_key=f"backlog-{uuid4()}",
                status=ProcessingOperationStatus(status),
            )
        )
    else:
        session.add(
            FileRegistrationOperation(
                **common,
                status=FileRegistrationStatus(status),
                idempotency_key=f"backlog-{uuid4()}",
                request_fingerprint="f" * 64,
                staging_key=str(uuid4()),
                original_filename="backlog.pdf",
                size_bytes=1,
                sha256="e" * 64,
                storage_key=str(uuid4()),
            )
        )
    await session.flush()


async def measure(session: AsyncSession, worker_type: WorkerType) -> OperationBacklog:
    return await measure_operation_backlog(
        session,
        worker_type,
        max_attempts=MAX_ATTEMPTS,
        stale_after_seconds=STALE_AFTER_SECONDS,
    )


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


both_queues = pytest.mark.parametrize("worker_type", list(WorkerType))


@pytest.mark.asyncio
@both_queues
async def test_backlog_older_than_thirty_days_is_counted_with_its_real_age(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)

    await add_operation(db_session, worker_type, project, status="pending", created_at=now - AGE)
    await add_operation(
        db_session,
        worker_type,
        project,
        status="retry_wait",
        created_at=now - AGE,
        next_attempt_at=now - timedelta(days=350),
        attempt_count=2,
    )
    await add_operation(
        db_session,
        worker_type,
        project,
        status="retry_wait",
        created_at=now - AGE,
        next_attempt_at=now + timedelta(hours=1),
        attempt_count=2,
    )
    after = await measure(db_session, worker_type)

    assert after.active_by_status["pending"] == before.active_by_status["pending"] + 1
    assert after.active_by_status["retry_wait"] == before.active_by_status["retry_wait"] + 2
    assert after.active_by_status["processing"] == before.active_by_status["processing"]
    assert after.oldest_pending_age_seconds == pytest.approx(400 * DAY, abs=60)
    assert after.due_retry_count == before.due_retry_count + 1
    assert after.oldest_due_retry_age_seconds == pytest.approx(350 * DAY, abs=60)
    assert after.oldest_claimable_age_seconds == pytest.approx(400 * DAY, abs=60)


@pytest.mark.asyncio
@both_queues
async def test_retry_that_is_not_due_yet_is_backlog_but_not_claimable(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)

    await add_operation(
        db_session,
        worker_type,
        project,
        status="retry_wait",
        created_at=now - AGE,
        next_attempt_at=now + timedelta(minutes=10),
        attempt_count=3,
    )
    after = await measure(db_session, worker_type)

    assert after.oldest_pending_age_seconds == pytest.approx(400 * DAY, abs=60)
    assert after.due_retry_count == before.due_retry_count
    if before.oldest_claimable_age_seconds is None:
        assert after.oldest_claimable_age_seconds is None
    else:
        assert after.oldest_claimable_age_seconds == pytest.approx(
            before.oldest_claimable_age_seconds, abs=60
        )


@pytest.mark.asyncio
@both_queues
async def test_old_active_attempts_and_expired_leases_are_visible(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)

    await add_operation(
        db_session,
        worker_type,
        project,
        status="processing",
        created_at=now - AGE,
        started_at=now - timedelta(days=390),
        lease_owner=str(uuid4()),
        lease_expires_at=now + timedelta(minutes=2),
        attempt_count=1,
    )
    await add_operation(
        db_session,
        worker_type,
        project,
        status="processing",
        created_at=now - AGE,
        started_at=now - timedelta(days=380),
        lease_owner=str(uuid4()),
        lease_expires_at=now - timedelta(days=380),
        attempt_count=1,
    )
    after = await measure(db_session, worker_type)

    assert after.active_by_status["processing"] == before.active_by_status["processing"] + 2
    assert after.oldest_active_attempt_age_seconds == pytest.approx(390 * DAY, abs=60)
    assert after.expired_lease_count == before.expired_lease_count + 1


@pytest.mark.asyncio
@both_queues
async def test_exhausted_operations_are_counted_and_dated_by_when_they_stopped(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)

    # Reached the limit, long ago.
    await add_operation(
        db_session,
        worker_type,
        project,
        status="needs_attention",
        created_at=now - AGE,
        attempt_count=MAX_ATTEMPTS,
    )
    # Stopped under a lower limit than today's: still exhausted.
    prefix = "PROCESSING" if worker_type is WorkerType.PROCESSING else "REGISTRATION"
    await add_operation(
        db_session,
        worker_type,
        project,
        status="needs_attention",
        created_at=now - AGE,
        attempt_count=2,
        last_error_code=f"{prefix}_ATTEMPTS_EXHAUSTED",
    )
    # Needs a person for another reason.
    await add_operation(
        db_session,
        worker_type,
        project,
        status="needs_attention",
        created_at=now - AGE,
        attempt_count=1,
    )
    after = await measure(db_session, worker_type)
    assert after.needs_attention_count == before.needs_attention_count + 3
    assert after.exhausted_count == before.exhausted_count + 2

    await add_operation(
        db_session,
        worker_type,
        project,
        status="needs_attention",
        created_at=now - AGE,
        updated_at=now,
        attempt_count=MAX_ATTEMPTS,
    )
    latest = await measure(db_session, worker_type)
    assert latest.exhausted_count == before.exhausted_count + 3
    assert latest.newest_exhausted_age_seconds == pytest.approx(0, abs=60)


@pytest.mark.asyncio
@both_queues
async def test_attempt_without_a_live_worker_is_reported_but_stays_leased(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)
    other_type = next(item for item in WorkerType if item is not worker_type)

    async def add_attempt(owner: str, *, lease_expires_at: datetime) -> None:
        await add_operation(
            db_session,
            worker_type,
            project,
            status="processing",
            created_at=now,
            started_at=now,
            lease_owner=owner,
            lease_expires_at=lease_expires_at,
            attempt_count=1,
        )

    def worker(*, kind: WorkerType, state: WorkerState, heartbeat_age: int) -> WorkerProcess:
        return WorkerProcess(
            worker_id=str(uuid4()),
            worker_type=kind.value,
            state=state.value,
            started_at=now - timedelta(hours=1),
            heartbeat_at=now - timedelta(seconds=heartbeat_age),
            stopped_at=now if state is WorkerState.STOPPED else None,
        )

    live = worker(kind=worker_type, state=WorkerState.READY, heartbeat_age=0)
    draining = worker(kind=worker_type, state=WorkerState.STOPPING, heartbeat_age=0)
    stale = worker(kind=worker_type, state=WorkerState.READY, heartbeat_age=600)
    stopped = worker(kind=worker_type, state=WorkerState.STOPPED, heartbeat_age=0)
    wrong_type = worker(kind=other_type, state=WorkerState.READY, heartbeat_age=0)
    db_session.add_all([live, draining, stale, stopped, wrong_type])
    await db_session.flush()

    in_lease = now + timedelta(minutes=2)
    for owner in (live, draining, stale, stopped, wrong_type):
        await add_attempt(owner.worker_id, lease_expires_at=in_lease)
    await add_attempt("never-registered", lease_expires_at=in_lease)
    # An expired lease has its own metric and is not counted twice.
    await add_attempt("never-registered", lease_expires_at=now - timedelta(seconds=1))
    after = await measure(db_session, worker_type)

    assert after.attempts_without_live_worker_count == before.attempts_without_live_worker_count + 4
    assert after.active_by_status["processing"] == before.active_by_status["processing"] + 7


@pytest.mark.asyncio
@both_queues
async def test_finished_operations_are_never_backlog(
    db_session: AsyncSession, worker_type: WorkerType
) -> None:
    project = await make_project(db_session)
    now = await database_now(db_session)
    before = await measure(db_session, worker_type)
    for status in ("completed", "failed"):
        await add_operation(
            db_session, worker_type, project, status=status, created_at=now - AGE, attempt_count=8
        )
    after = await measure(db_session, worker_type)
    assert after.active_by_status == before.active_by_status
    assert after.needs_attention_count == before.needs_attention_count
    assert after.exhausted_count == before.exhausted_count


@pytest.mark.asyncio(loop_scope="module")
async def test_endpoints_report_old_work_and_only_bounded_labels() -> None:
    async with AsyncSessionFactory() as session, session.begin():
        now = await database_now(session)
        project = await make_project(session)
        operator = User(
            email=f"backlog-{uuid4()}@example.test",
            password_hash="unused-in-integration-test",
            is_platform_operator=True,
        )
        worker = WorkerProcess(
            worker_id=str(uuid4()),
            worker_type=WorkerType.PROCESSING.value,
            state=WorkerState.READY.value,
            started_at=now,
            heartbeat_at=now,
        )
        session.add_all([operator, worker])
        await session.flush()
        ids = {"user": operator.id, "project": project.id, "workspace": project.workspace_id}
        worker_id = worker.worker_id
        for worker_type in WorkerType:
            await add_operation(
                session,
                worker_type,
                project,
                status="processing",
                created_at=now - AGE,
                started_at=now - AGE,
                lease_owner=worker_id,
                lease_expires_at=now - AGE,
                attempt_count=1,
            )
    headers = {"Authorization": f"Bearer {create_access_token(ids['user'], get_settings())}"}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            snapshot = await client.get("/health/metrics", headers=headers)
            exposition = await client.get("/health/metrics/prometheus", headers=headers)
        assert snapshot.status_code == exposition.status_code == 200
        backlog = snapshot.json()["operation_backlog"]
        assert snapshot.json()["expired_processing_leases"] >= 1
        for worker_type in WorkerType:
            queue = backlog[worker_type.value]
            assert queue["expired_lease_count"] >= 1
            assert queue["oldest_active_attempt_age_seconds"] >= 400 * DAY - 60
            assert (
                f'forgestruct_operation_expired_leases{{operation_type="{worker_type.value}"}} '
                f"{queue['expired_lease_count']}"
            ) in exposition.text.splitlines()

        labels = dict.fromkeys(re.findall(r'[{,](\w+)="', exposition.text))
        assert set(labels) <= {
            "operation_type",
            "status",
            "worker_type",
            "state",
            "kind",
            "volume",
            "direction",
        }
        for secret in (*ids.values(), worker_id):
            assert str(secret) not in exposition.text
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            for model in (ProcessingOperation, FileRegistrationOperation):
                await session.execute(delete(model).where(model.project_id == ids["project"]))
            await session.execute(delete(WorkerProcess).where(WorkerProcess.worker_id == worker_id))
            await session.execute(delete(Project).where(Project.id == ids["project"]))
            await session.execute(delete(Workspace).where(Workspace.id == ids["workspace"]))
            await session.execute(delete(User).where(User.id == ids["user"]))
