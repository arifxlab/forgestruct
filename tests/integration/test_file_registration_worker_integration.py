import hashlib
from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
from backend.app.db.session import dispose_database_engine
from backend.app.models.enums import FileAssetStatus, FileRegistrationStatus
from backend.app.models.file_asset import FileAsset  # noqa: F401
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch  # noqa: F401
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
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
    await session.commit()
    return operation


async def make_chunks(content: bytes) -> AsyncGenerator[bytes, None]:
    yield content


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

    staged = await staging.stage(
        make_chunks(content),
        staging_key=staging_key,
        max_size_bytes=1024,
    )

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

    staged = await staging.stage(
        make_chunks(content),
        staging_key=staging_key,
        max_size_bytes=1024,
    )

    operation = await create_pending_operation(
        db_session,
        project,
        staging_key=staged.staging_key,
        storage_key=storage_key,
        content=content,
    )

    # Simulate publication succeeding before a worker interruption.
    await storage.store(staged.path, storage_key)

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

    staged = await staging.stage(
        make_chunks(content),
        staging_key=staging_key,
        max_size_bytes=1024,
    )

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
