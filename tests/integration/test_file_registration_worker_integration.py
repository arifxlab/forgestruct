import hashlib
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
from backend.app.db.session import dispose_database_engine
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset  # noqa: F401
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch  # noqa: F401
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.storage_write_intents import (
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from backend.app.staging.exceptions import StagingObjectNotFoundError
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_project(session: AsyncSession) -> Project:
    workspace = Workspace(name=f"Worker Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Worker Project {uuid4()}",
    )
    session.add(project)
    await session.flush()
    await session.commit()
    return project


async def create_pending_operation(
    session: AsyncSession,
    project: Project,
    *,
    staging_key: str,
    storage_key: str,
    content: bytes,
) -> FileRegistrationOperation:
    operation = FileRegistrationOperation(
        project_id=project.id,
        status=FileRegistrationStatus.PENDING,
        idempotency_key=f"worker-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=staging_key,
        original_filename="worker-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=storage_key,
        attempt_count=0,
        lease_generation=0,
    )
    session.add(operation)
    await session.flush()
    staging_intents = (
        await session.scalars(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == "local",
                StorageWriteIntent.object_key == staging_key,
                StorageWriteIntent.object_kind.in_(
                    (
                        StorageWriteIntentObjectKind.STAGING_INCOMING,
                        StorageWriteIntentObjectKind.STAGING_READY,
                    )
                ),
            )
            .with_for_update()
        )
    ).all()
    for intent in staging_intents:
        intent.registration_operation_id = operation.id
        intent.is_orphan_cleanup = False
    session.add(
        StorageWriteIntent(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=storage_key,
            registration_operation_id=operation.id,
        )
    )
    await session.commit()
    return operation


async def make_chunks(content: bytes) -> AsyncGenerator[bytes, None]:
    yield content


async def stage_with_intents(
    session: AsyncSession,
    staging: LocalDurableStaging,
    staging_key: str,
    content: bytes,
):
    staging_quota_bytes = get_settings().staging_total_quota_bytes
    await reserve_registration_staging_intents(
        session,
        staging_key,
        reserved_bytes=1024,
        quota_bytes=staging_quota_bytes,
    )
    await mark_registration_staging_writing(session, staging_key)
    staged = await staging.stage(
        make_chunks(content),
        staging_key=staging_key,
        max_size_bytes=1024,
    )
    await mark_registration_staging_published(
        session,
        staging_key,
        size_bytes=staged.size_bytes,
    )
    return staged


def create_worker_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


def create_worker(
    session: AsyncSession,
    tmp_path,
) -> tuple[FileRegistrationWorker, LocalDurableStaging, LocalStorageBackend]:
    staging = LocalDurableStaging(tmp_path / "staging")
    storage = LocalStorageBackend(tmp_path / "storage")

    settings = get_settings().model_copy(update={"registration_worker_lease_renewal_seconds": 3600})

    worker = FileRegistrationWorker(
        session_factory=create_worker_session_factory(session),
        staging=staging,
        storage=storage,
        settings=settings,
        worker_id=f"test-worker-{uuid4()}",
    )

    return worker, staging, storage


@pytest.mark.asyncio
async def test_worker_registers_staged_file_and_completes_operation(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    content = b"ForgeStruct worker integration test PDF content"
    staging_key = str(uuid4())
    storage_key = str(uuid4())

    project = await create_project(db_session)
    worker, staging, storage = create_worker(db_session, tmp_path)

    staged = await stage_with_intents(db_session, staging, staging_key, content)

    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=storage_key,
        content=content,
    )

    result = await worker.run_once()

    await db_session.refresh(operation)

    assert result.operation_id == operation.id
    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    assert operation.status == FileRegistrationStatus.COMPLETED
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None

    stored = await storage.inspect(storage_key)

    assert stored.size_bytes == len(content)
    assert stored.sha256 == hashlib.sha256(content).hexdigest()

    with pytest.raises(StagingObjectNotFoundError):
        await staging.inspect(staging_key)

    ready_intent = await db_session.scalar(
        select(StorageWriteIntent).where(
            StorageWriteIntent.registration_operation_id == operation.id,
            StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
        )
    )
    assert ready_intent is not None
    assert ready_intent.state == StorageWriteIntentState.PURGED
    assert ready_intent.file_asset_id is not None


@pytest.mark.asyncio
async def test_file_waits_for_storage_space_without_using_up_its_attempts(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    content = b"accepted before the storage volume filled up"
    project = await create_project(db_session)
    worker, staging, storage = create_worker(db_session, tmp_path)
    staged = await stage_with_intents(db_session, staging, str(uuid4()), content)
    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=str(uuid4()),
        content=content,
    )

    # No volume has this much room, so the storage backend sees a full one.
    worker._storage = LocalStorageBackend(tmp_path / "storage", min_free_bytes=2**62)
    for _ in range(get_settings().registration_worker_max_attempts + 1):
        result = await worker.run_once()
        await db_session.refresh(operation)

        assert result.outcome == RegistrationWorkerOutcome.RETRY_WAIT
        assert operation.status == FileRegistrationStatus.RETRY_WAIT
        assert operation.last_error_code == "storage_capacity_unavailable"
        assert operation.attempt_count == 0
        assert not await storage.exists(operation.storage_key)
        assert (await staging.inspect(staged.staging_key)).size_bytes == len(content)
        operation.next_attempt_at = func.clock_timestamp()
        await db_session.commit()

    worker._storage = storage
    result = await worker.run_once()
    await db_session.refresh(operation)

    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    assert (await storage.inspect(operation.storage_key)).sha256 == operation.sha256


@pytest.mark.asyncio
async def test_worker_keeps_completed_registration_when_staging_cleanup_fails(
    db_session: AsyncSession,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = b"ForgeStruct worker staging cleanup failure test"
    staging_key = str(uuid4())
    storage_key = str(uuid4())

    project = await create_project(db_session)
    worker, staging, _storage = create_worker(db_session, tmp_path)
    staged = await stage_with_intents(db_session, staging, staging_key, content)
    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=storage_key,
        content=content,
    )
    monkeypatch.setattr(
        staging,
        "delete_ready_with_intent",
        AsyncMock(side_effect=OSError("sensitive local path")),
    )

    result = await worker.run_once()
    await db_session.refresh(operation)

    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    assert operation.status == FileRegistrationStatus.COMPLETED
    assert (await staging.inspect(staging_key)).size_bytes == len(content)

    asset = await db_session.scalar(
        select(FileAsset).where(FileAsset.registration_operation_id == operation.id)
    )

    assert asset is not None
    assert asset.project_id == project.id
    assert asset.storage_key == storage_key
    assert asset.status == FileAssetStatus.AVAILABLE

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 1


@pytest.mark.asyncio
async def test_worker_reuses_existing_matching_permanent_object(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    content = b"Existing permanent object recovery test"
    staging_key = str(uuid4())
    storage_key = str(uuid4())

    project = await create_project(db_session)
    worker, staging, storage = create_worker(db_session, tmp_path)

    staged = await stage_with_intents(db_session, staging, staging_key, content)

    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=storage_key,
        content=content,
    )

    # Simulate publication succeeding before a worker interruption.
    await storage.store(staging._ready / staged.staging_key, storage_key)

    result = await worker.run_once()

    await db_session.refresh(operation)

    assert result.operation_id == operation.id
    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    assert operation.status == FileRegistrationStatus.COMPLETED

    stored = await storage.inspect(storage_key)

    assert stored.size_bytes == len(content)
    assert stored.sha256 == hashlib.sha256(content).hexdigest()

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 1


@pytest.mark.asyncio
async def test_worker_marks_missing_staging_object_as_needs_attention(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    content = b"Missing staging object test"
    staging_key = str(uuid4())
    storage_key = str(uuid4())

    project = await create_project(db_session)
    worker, staging, storage = create_worker(db_session, tmp_path)

    staged = await stage_with_intents(db_session, staging, staging_key, content)

    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=storage_key,
        content=content,
    )

    # Simulate staging data disappearing before worker processing.
    await staging.delete_ready(staging_key)

    result = await worker.run_once()

    await db_session.refresh(operation)

    assert result.operation_id == operation.id
    assert result.outcome == RegistrationWorkerOutcome.NEEDS_ATTENTION
    assert operation.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None

    assert not await storage.exists(storage_key)

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 0
