import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import FileRegistrationStatus
from backend.app.models.file_asset import FileAsset  # noqa: F401
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch  # noqa: F401
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_claim import claim_next_registration
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_project(session: AsyncSession) -> Project:
    workspace = Workspace(name=f"Claim Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Claim Project {uuid4()}",
    )
    session.add(project)
    await session.flush()
    await session.commit()
    return project


async def create_operation(
    session: AsyncSession,
    project: Project,
    *,
    status: FileRegistrationStatus = FileRegistrationStatus.PENDING,
    attempt_count: int = 0,
    lease_generation: int = 0,
    lease_owner: str | None = None,
    lease_expires_at: datetime | None = None,
    next_attempt_at: datetime | None = None,
    created_at: datetime | None = None,
    last_attempt_started_at: datetime | None = None,
) -> FileRegistrationOperation:
    operation = FileRegistrationOperation(
        project_id=project.id,
        status=status,
        idempotency_key=f"claim-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=str(uuid4()),
        original_filename="claim-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        attempt_count=attempt_count,
        lease_generation=lease_generation,
        lease_owner=lease_owner,
        lease_expires_at=lease_expires_at,
        next_attempt_at=next_attempt_at,
        created_at=created_at,
        last_attempt_started_at=last_attempt_started_at,
    )
    session.add(operation)
    await session.flush()
    await session.commit()
    return operation


@pytest.mark.asyncio
async def test_claims_pending_operation_and_creates_first_lease(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(db_session, project)

    claim = await claim_next_registration(
        db_session,
        worker_id="worker-pending",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is not None
    assert claim.operation_id == operation.id
    assert claim.project_id == project.id
    assert claim.attempt_count == 1
    assert claim.lease_generation == 1
    assert claim.lease_owner == "worker-pending"
    assert claim.lease_expires_at > datetime.now(UTC)
    assert claim.staging_key == operation.staging_key
    assert claim.storage_key == operation.storage_key

    persisted = await db_session.get(FileRegistrationOperation, operation.id)
    assert persisted is not None
    assert persisted.status == FileRegistrationStatus.PROCESSING
    assert persisted.attempt_count == 1
    assert persisted.lease_generation == 1
    assert persisted.lease_owner == "worker-pending"
    assert persisted.lease_expires_at == claim.lease_expires_at
    assert persisted.next_attempt_at is None


@pytest.mark.asyncio
async def test_claims_due_retry_but_leaves_future_retry_waiting(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    now = datetime.now(UTC)

    due_operation = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.RETRY_WAIT,
        attempt_count=1,
        next_attempt_at=now - timedelta(seconds=10),
    )
    future_operation = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.RETRY_WAIT,
        attempt_count=1,
        next_attempt_at=now + timedelta(hours=1),
    )

    claim = await claim_next_registration(
        db_session,
        worker_id="worker-retry",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is not None
    assert claim.operation_id == due_operation.id
    assert claim.attempt_count == 2
    assert claim.lease_generation == 1

    future_persisted = await db_session.get(
        FileRegistrationOperation,
        future_operation.id,
    )
    assert future_persisted is not None
    assert future_persisted.status == FileRegistrationStatus.RETRY_WAIT
    assert future_persisted.next_attempt_at == future_operation.next_attempt_at


@pytest.mark.asyncio
async def test_reclaims_expired_processing_lease_with_higher_generation(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PROCESSING,
        attempt_count=2,
        lease_generation=4,
        lease_owner="previous-worker",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )

    claim = await claim_next_registration(
        db_session,
        worker_id="replacement-worker",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is not None
    assert claim.operation_id == operation.id
    assert claim.attempt_count == 3
    assert claim.lease_generation == 5
    assert claim.lease_owner == "replacement-worker"
    assert claim.lease_expires_at > datetime.now(UTC)

    persisted = await db_session.get(FileRegistrationOperation, operation.id)
    assert persisted is not None
    assert persisted.status == FileRegistrationStatus.PROCESSING
    assert persisted.lease_generation == 5
    assert persisted.lease_owner == "replacement-worker"
    assert persisted.recovery_count == 1
    assert persisted.last_recovered_at is not None


@pytest.mark.asyncio
async def test_does_not_claim_processing_operation_with_unexpired_lease(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=1,
        lease_owner="active-worker",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    claim = await claim_next_registration(
        db_session,
        worker_id="other-worker",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is None

    persisted = await db_session.get(FileRegistrationOperation, operation.id)
    assert persisted is not None
    assert persisted.status == FileRegistrationStatus.PROCESSING
    assert persisted.attempt_count == 1
    assert persisted.lease_generation == 1
    assert persisted.lease_owner == "active-worker"


@pytest.mark.asyncio
async def test_exhausted_operation_moves_to_attention_without_blocking_work(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)

    exhausted = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PENDING,
        attempt_count=8,
        created_at=datetime.now(UTC) - timedelta(minutes=2),
    )
    eligible = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PENDING,
        created_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    expired_at_max_attempts = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PROCESSING,
        attempt_count=8,
        lease_generation=3,
        lease_owner="dead-registration-worker",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        created_at=datetime.now(UTC) - timedelta(minutes=3),
        last_attempt_started_at=datetime.now(UTC) - timedelta(minutes=2),
    )

    claim = await claim_next_registration(
        db_session,
        worker_id="worker-after-exhaustion",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is not None
    assert claim.operation_id == eligible.id
    assert claim.attempt_count == 1

    exhausted_persisted = await db_session.get(
        FileRegistrationOperation,
        exhausted.id,
    )
    assert exhausted_persisted is not None
    assert exhausted_persisted.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert exhausted_persisted.lease_owner is None
    assert exhausted_persisted.lease_expires_at is None
    assert exhausted_persisted.next_attempt_at is None

    recovered_persisted = await db_session.get(
        FileRegistrationOperation,
        expired_at_max_attempts.id,
    )
    assert recovered_persisted is not None
    assert recovered_persisted.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert recovered_persisted.last_attempt_started_at is not None
    assert recovered_persisted.last_attempt_finished_at is not None
    assert recovered_persisted.lease_generation == 4
    assert recovered_persisted.recovery_count == 1
    assert recovered_persisted.last_recovered_at is not None
    assert recovered_persisted.last_error_code == "REGISTRATION_ATTEMPTS_EXHAUSTED"


@pytest.mark.asyncio
async def test_missing_claim_metadata_moves_operation_to_attention_without_poisoning_queue(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    invalid = await create_operation(
        db_session,
        project,
        created_at=datetime.now(UTC) - timedelta(minutes=2),
    )
    eligible = await create_operation(
        db_session,
        project,
        created_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    invalid.staging_key = None
    await db_session.commit()

    claim = await claim_next_registration(
        db_session,
        worker_id="worker-after-invalid-registration",
        lease_seconds=120,
        max_attempts=8,
    )

    assert claim is not None
    assert claim.operation_id == eligible.id
    invalid_persisted = await db_session.get(FileRegistrationOperation, invalid.id)
    assert invalid_persisted is not None
    assert invalid_persisted.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert invalid_persisted.attempt_count == 0
    assert invalid_persisted.lease_owner is None
    assert invalid_persisted.lease_expires_at is None
    assert invalid_persisted.last_error_code == "REGISTRATION_OPERATION_DATA_INVALID"
    assert invalid_persisted.recovery_count == 0
    assert invalid_persisted.last_recovered_at is None


async def create_committed_operations(
    count: int,
) -> tuple[UUID, list[UUID]]:
    workspace = Workspace(name=f"Concurrent Claim Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Concurrent Claim Project {uuid4()}",
    )

    async with AsyncSessionFactory() as session:
        session.add_all([workspace, project])
        await session.flush()

        operations = [
            FileRegistrationOperation(
                project_id=project.id,
                status=FileRegistrationStatus.PENDING,
                idempotency_key=f"concurrent-claim-{uuid4()}",
                request_fingerprint="c" * 64,
                staging_key=str(uuid4()),
                original_filename=f"concurrent-{index}.pdf",
                original_extension=".pdf",
                declared_media_type="application/pdf",
                size_bytes=256,
                sha256="d" * 64,
                storage_backend="local",
                storage_key=str(uuid4()),
            )
            for index in range(count)
        ]

        session.add_all(operations)
        await session.flush()

        workspace_id = workspace.id
        operation_ids = [operation.id for operation in operations]
        await session.commit()

    return workspace_id, operation_ids


async def cleanup_committed_operations(
    workspace_id: UUID,
    operation_ids: list[UUID],
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        operations = await session.scalars(
            select(FileRegistrationOperation).where(FileRegistrationOperation.id.in_(operation_ids))
        )
        project_ids = {operation.project_id for operation in operations}

        await session.execute(
            delete(FileRegistrationOperation).where(FileRegistrationOperation.id.in_(operation_ids))
        )
        await session.execute(delete(Project).where(Project.id.in_(project_ids)))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_workers_claim_distinct_operations() -> None:
    workspace_id, operation_ids = await create_committed_operations(2)

    async def claim(worker_id: str):
        async with AsyncSessionFactory() as session:
            return await claim_next_registration(
                session,
                worker_id=worker_id,
                lease_seconds=120,
                max_attempts=8,
            )

    try:
        first_claim, second_claim = await asyncio.gather(
            claim("concurrent-worker-a"),
            claim("concurrent-worker-b"),
        )

        assert first_claim is not None
        assert second_claim is not None
        assert first_claim.operation_id != second_claim.operation_id
        assert {first_claim.operation_id, second_claim.operation_id} == set(operation_ids)
        assert first_claim.lease_generation == 1
        assert second_claim.lease_generation == 1
    finally:
        await cleanup_committed_operations(workspace_id, operation_ids)
