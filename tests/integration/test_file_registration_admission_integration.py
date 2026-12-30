import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.auth import create_access_token, get_auth_db_session, hash_password
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine, get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    IngestionSourceType,
    IngestionStatus,
    ProjectStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.file_deletion import request_file_deletion
from backend.app.services.file_registration_admission import (
    IdempotencyConflictError,
    IngestionBatchNotFoundError,
    IngestionBatchNotWritableError,
    ProjectArchivedError,
    StagedObjectMetadataMismatchError,
    StagingObjectAlreadyClaimedError,
    admit_file_registration,
)
from backend.app.services.project_storage_quota import (
    GlobalStorageQuotaExceededError,
    ProjectStorageQuotaExceededError,
    ProjectStorageUsageUnknownError,
    ensure_project_storage_capacity,
)
from backend.app.services.staging_quota import StagingStorageQuotaExceededError
from backend.app.services.storage_write_intents import (
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from backend.app.staging.local import LocalDurableStaging
from backend.app.staging.types import StagedObject
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

_STAGED_OBJECT_KEYS_TO_CLEAN_UP: set[str] = set()


@pytest_asyncio.fixture(loop_scope="module")
async def db_session(
    _cleanup_staged_objects_after_test: None,
) -> AsyncGenerator[AsyncSession, None]:
    settings = get_settings()
    test_engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
    )
    try:
        async with test_engine.connect() as connection:
            outer_transaction = await connection.begin()
            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await outer_transaction.rollback()
    finally:
        await test_engine.dispose()


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@pytest_asyncio.fixture(loop_scope="module", autouse=True)
async def _cleanup_staged_objects_after_test() -> AsyncGenerator[None, None]:
    _STAGED_OBJECT_KEYS_TO_CLEAN_UP.clear()
    yield
    await cleanup_staging_intents(set(_STAGED_OBJECT_KEYS_TO_CLEAN_UP))
    _STAGED_OBJECT_KEYS_TO_CLEAN_UP.clear()


async def create_project(session: AsyncSession) -> Project:
    """Create and persist a project for an admission test."""

    workspace = Workspace(name=f"Admission Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name="Admission Test Project",
    )

    session.add(project)
    await session.flush()
    await session.commit()

    return project


async def create_batch(
    session: AsyncSession,
    project: Project,
    *,
    status: IngestionStatus = IngestionStatus.PENDING,
) -> IngestionBatch:
    """Create a batch with a database-consistent status."""
    batch = IngestionBatch(
        project=project,
        source_type=IngestionSourceType.SINGLE_FILE,
        status=status,
        completed_at=(
            datetime.now(UTC)
            if status in (IngestionStatus.COMPLETED, IngestionStatus.FAILED)
            else None
        ),
    )
    session.add(batch)
    await session.flush()
    await session.commit()
    return batch


async def make_staged_object(
    staging: LocalDurableStaging,
    content: bytes,
    *,
    max_size_bytes: int = 1024 * 1024,
    staging_quota_bytes: int | None = None,
):
    """Publish test content through the durable staging adapter."""

    async def chunks() -> AsyncIterable[bytes]:
        yield content

    staging_key = str(uuid4())
    _STAGED_OBJECT_KEYS_TO_CLEAN_UP.add(staging_key)
    settings = get_settings()
    quota_bytes = staging_quota_bytes or settings.staging_total_quota_bytes
    async with AsyncSessionFactory() as session:
        await reserve_registration_staging_intents(
            session,
            staging_key,
            reserved_bytes=max_size_bytes,
            quota_bytes=quota_bytes,
        )
        await mark_registration_staging_writing(session, staging_key)
    staged_object = await staging.stage(
        chunks(),
        staging_key=staging_key,
        max_size_bytes=max_size_bytes,
    )
    async with AsyncSessionFactory() as session:
        await mark_registration_staging_published(
            session,
            staging_key,
            size_bytes=staged_object.size_bytes,
        )
    return staged_object


async def create_committed_projects(count: int) -> tuple[UUID, list[UUID]]:
    """Create committed projects visible to independent database sessions."""
    workspace = Workspace(name=f"Concurrency Workspace {uuid4()}")
    projects = [
        Project(
            workspace=workspace,
            name=f"Concurrency Project {index} {uuid4()}",
        )
        for index in range(count)
    ]
    async with AsyncSessionFactory() as session:
        session.add_all([workspace, *projects])
        await session.flush()
        workspace_id = workspace.id
        project_ids = [project.id for project in projects]
        await session.commit()
    return workspace_id, project_ids


async def cleanup_committed_projects(
    workspace_id: UUID,
    project_ids: list[UUID],
) -> None:
    """Remove committed concurrency-test records in foreign-key-safe order."""
    async with AsyncSessionFactory() as session, session.begin():
        operation_ids = select(FileRegistrationOperation.id).where(
            FileRegistrationOperation.project_id.in_(project_ids)
        )
        await session.execute(
            delete(StorageWriteIntent).where(
                StorageWriteIntent.registration_operation_id.in_(operation_ids)
            )
        )
        await session.execute(
            delete(StorageWriteIntent).where(StorageWriteIntent.project_id.in_(project_ids))
        )
        await session.execute(
            delete(FileRegistrationOperation).where(
                FileRegistrationOperation.project_id.in_(project_ids)
            )
        )
        await session.execute(delete(Project).where(Project.id.in_(project_ids)))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


async def cleanup_staging_intents(staging_keys: set[str]) -> None:
    if not staging_keys:
        return
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            delete(StorageWriteIntent).where(
                StorageWriteIntent.object_key.in_(staging_keys),
                StorageWriteIntent.object_kind.in_(
                    (
                        StorageWriteIntentObjectKind.STAGING_INCOMING,
                        StorageWriteIntentObjectKind.STAGING_READY,
                    )
                ),
            )
        )


async def admit_with_independent_session(
    staging: LocalDurableStaging,
    *,
    project_id: UUID,
    staged_object,
    idempotency_key: str,
    storage_project_quota_bytes: int = 10737418240,
    storage_total_quota_bytes: int = 1099511627776,
) -> FileRegistrationOperation:
    async with AsyncSessionFactory() as session:
        return await admit_file_registration(
            session,
            staging,
            project_id=project_id,
            staged_object=staged_object,
            idempotency_key=idempotency_key,
            original_filename="concurrent.pdf",
            storage_backend="local",
            declared_media_type="application/pdf",
            storage_project_quota_bytes=storage_project_quota_bytes,
            storage_total_quota_bytes=storage_total_quota_bytes,
        )


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_persists_pending_operation_without_creating_asset(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    content = b"ForgeStruct durable registration admission"
    project = await create_project(db_session)
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(staging, content)

    operation = await admit_file_registration(
        db_session,
        staging,
        project_id=project.id,
        staged_object=staged_object,
        idempotency_key="admission-success-001",
        original_filename="documents/report.PDF",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    assert operation.id is not None
    assert operation.project_id == project.id
    assert operation.status == FileRegistrationStatus.PENDING
    assert operation.idempotency_key == "admission-success-001"
    assert operation.staging_key == staged_object.staging_key
    assert operation.original_filename == "report.PDF"
    assert operation.original_extension == ".pdf"
    assert operation.declared_media_type == "application/pdf"
    assert operation.size_bytes == len(content)
    assert operation.sha256 == staged_object.sha256
    assert operation.storage_backend == "local"
    assert operation.storage_key == str(operation.id)
    assert operation.attempt_count == 0
    assert operation.lease_generation == 0

    persisted_operation = await db_session.scalar(
        select(FileRegistrationOperation).where(FileRegistrationOperation.id == operation.id)
    )

    assert persisted_operation is not None
    assert persisted_operation.status == FileRegistrationStatus.PENDING
    persistent_intent = await db_session.scalar(
        select(StorageWriteIntent).where(
            StorageWriteIntent.registration_operation_id == operation.id,
            StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        )
    )
    assert persistent_intent is not None
    assert persistent_intent.size_bytes == len(content)

    asset_count = await db_session.scalar(
        select(func.count()).select_from(FileAsset).where(FileAsset.project_id == project.id)
    )

    assert asset_count == 0


@pytest.mark.asyncio(loop_scope="module")
async def test_identical_replay_returns_existing_operation_after_staging_cleanup(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    content = b"ForgeStruct idempotent admission replay"
    project = await create_project(db_session)
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(staging, content)

    first_operation = await admit_file_registration(
        db_session,
        staging,
        project_id=project.id,
        staged_object=staged_object,
        idempotency_key="admission-replay-001",
        original_filename="report.pdf",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    await staging.delete_ready(staged_object.staging_key)

    replayed_operation = await admit_file_registration(
        db_session,
        staging,
        project_id=project.id,
        staged_object=staged_object,
        idempotency_key="admission-replay-001",
        original_filename="report.pdf",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    assert replayed_operation.id == first_operation.id
    assert replayed_operation.request_fingerprint == first_operation.request_fingerprint


@pytest.mark.asyncio(loop_scope="module")
async def test_reusing_idempotency_key_for_different_content_raises_conflict(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    project = await create_project(db_session)
    staging = LocalDurableStaging(tmp_path / "staging")

    first_staged_object = await make_staged_object(
        staging,
        b"First document content",
    )
    second_staged_object = await make_staged_object(
        staging,
        b"Different document content",
    )

    await admit_file_registration(
        db_session,
        staging,
        project_id=project.id,
        staged_object=first_staged_object,
        idempotency_key="admission-conflict-001",
        original_filename="report.pdf",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    with pytest.raises(IdempotencyConflictError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=project.id,
            staged_object=second_staged_object,
            idempotency_key="admission-conflict-001",
            original_filename="report.pdf",
            storage_backend="local",
            declared_media_type="application/pdf",
        )

    second_metadata = await staging.inspect(second_staged_object.staging_key)

    assert second_metadata.size_bytes == second_staged_object.size_bytes
    assert second_metadata.sha256 == second_staged_object.sha256


@pytest.mark.asyncio(loop_scope="module")
async def test_staging_object_cannot_be_claimed_by_two_operations(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    from backend.app.services.file_registration_admission import (
        StagingObjectAlreadyClaimedError,
    )

    project = await create_project(db_session)
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(
        staging,
        b"One staging object, one registration operation",
    )

    first_operation = await admit_file_registration(
        db_session,
        staging,
        project_id=project.id,
        staged_object=staged_object,
        idempotency_key="staging-ownership-001",
        original_filename="first.pdf",
        storage_backend="local",
    )

    with pytest.raises(StagingObjectAlreadyClaimedError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=project.id,
            staged_object=staged_object,
            idempotency_key="staging-ownership-002",
            original_filename="second.pdf",
            storage_backend="local",
        )

    persisted_operation = await db_session.scalar(
        select(FileRegistrationOperation).where(
            FileRegistrationOperation.staging_key == staged_object.staging_key
        )
    )

    assert persisted_operation is not None
    assert persisted_operation.id == first_operation.id


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_rejects_staged_metadata_that_does_not_match_content(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    project = await create_project(db_session)
    project_id = project.id
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(
        staging,
        b"Original staged content",
    )
    tampered_object = replace(
        staged_object,
        size_bytes=staged_object.size_bytes + 1,
    )

    with pytest.raises(StagedObjectMetadataMismatchError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=project_id,
            staged_object=tampered_object,
            idempotency_key="admission-tampered-metadata-001",
            original_filename="report.pdf",
            storage_backend="local",
        )

    operation_count = await db_session.scalar(
        select(func.count())
        .select_from(FileRegistrationOperation)
        .where(FileRegistrationOperation.project_id == project_id)
    )
    assert operation_count == 0


@pytest.mark.asyncio(loop_scope="module")
async def test_batch_from_another_project_rejects_new_registration_admission(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    first_project = await create_project(db_session)
    foreign_project = await create_project(db_session)
    foreign_batch = await create_batch(db_session, foreign_project)
    first_project_id = first_project.id
    foreign_batch_id = foreign_batch.id
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(staging, b"Cross-project batch document")

    with pytest.raises(IngestionBatchNotFoundError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=first_project_id,
            staged_object=staged_object,
            idempotency_key="admission-foreign-batch-001",
            original_filename="report.pdf",
            storage_backend="local",
            ingestion_batch_id=foreign_batch_id,
        )

    operation_count = await db_session.scalar(
        select(func.count())
        .select_from(FileRegistrationOperation)
        .where(FileRegistrationOperation.project_id == first_project_id)
    )
    assert operation_count == 0


@pytest.mark.parametrize(
    "batch_status",
    [IngestionStatus.COMPLETED, IngestionStatus.FAILED],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_terminal_batch_rejects_new_registration_admission(
    db_session: AsyncSession,
    tmp_path: Path,
    batch_status: IngestionStatus,
) -> None:
    project = await create_project(db_session)
    batch = await create_batch(db_session, project, status=batch_status)
    project_id = project.id
    batch_id = batch.id
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(staging, b"Terminal batch document")

    with pytest.raises(IngestionBatchNotWritableError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=project_id,
            staged_object=staged_object,
            idempotency_key=f"admission-terminal-{batch_status.value}",
            original_filename="report.pdf",
            storage_backend="local",
            ingestion_batch_id=batch_id,
        )

    operation_count = await db_session.scalar(
        select(func.count())
        .select_from(FileRegistrationOperation)
        .where(FileRegistrationOperation.ingestion_batch_id == batch_id)
    )
    assert operation_count == 0


@pytest.mark.asyncio(loop_scope="module")
async def test_archived_project_rejects_new_registration_admission(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    project = await create_project(db_session)
    project_id = project.id
    project.status = ProjectStatus.ARCHIVED
    project.archived_at = datetime.now(UTC)
    await db_session.commit()
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_object = await make_staged_object(
        staging,
        b"Archived project document",
    )

    with pytest.raises(ProjectArchivedError):
        await admit_file_registration(
            db_session,
            staging,
            project_id=project_id,
            staged_object=staged_object,
            idempotency_key="admission-archived-001",
            original_filename="report.pdf",
            storage_backend="local",
        )

    operation_count = await db_session.scalar(
        select(func.count())
        .select_from(FileRegistrationOperation)
        .where(FileRegistrationOperation.project_id == project_id)
    )
    assert operation_count == 0


@pytest.mark.asyncio(loop_scope="module")
async def test_unknown_persistent_object_size_blocks_storage_admission(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(1)
    project_id = project_ids[0]
    staging_key: str | None = None
    try:
        async with AsyncSessionFactory() as session, session.begin():
            session.add(
                StorageWriteIntent(
                    backend="local",
                    object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    object_key=str(uuid4()),
                    project_id=project_id,
                    is_orphan_cleanup=True,
                    state=StorageWriteIntentState.WRITING,
                    size_bytes=None,
                )
            )
        staging = LocalDurableStaging(tmp_path / "staging")
        staged_object = await make_staged_object(staging, b"quota cannot be verified")
        staging_key = staged_object.staging_key

        with pytest.raises(ProjectStorageUsageUnknownError):
            await admit_with_independent_session(
                staging,
                project_id=project_id,
                staged_object=staged_object,
                idempotency_key="admission-unknown-storage-size",
                storage_project_quota_bytes=1024,
            )
    finally:
        await cleanup_committed_projects(workspace_id, project_ids)
        if staging_key is not None:
            await cleanup_staging_intents({staging_key})


@pytest.mark.asyncio(loop_scope="module")
async def test_deleted_asset_keeps_quota_reserved_until_storage_purge(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    asset = FileAsset(
        project_id=project.id,
        original_filename="deleted.pdf",
        sha256="a" * 64,
        size_bytes=9,
        storage_backend="local",
        storage_key=f"deleted/{uuid4()}",
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(asset)
    await db_session.flush()
    db_session.add(
        StorageWriteIntent(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=asset.storage_key,
            file_asset_id=asset.id,
            state=StorageWriteIntentState.PUBLISHED,
            published_at=datetime.now(UTC),
            size_bytes=asset.size_bytes,
        )
    )
    await db_session.flush()

    deletion_session = AsyncSession(
        bind=db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        await request_file_deletion(deletion_session, asset.id, actor_user_id=uuid4())
    finally:
        await deletion_session.close()

    with pytest.raises(ProjectStorageQuotaExceededError):
        await ensure_project_storage_capacity(
            db_session,
            project_id=project.id,
            additional_bytes=2,
            quota_bytes=10,
        )


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_admission_with_same_idempotency_key_creates_one_operation(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(1)
    project_id = project_ids[0]
    try:
        staging = LocalDurableStaging(tmp_path / "staging")
        content = b"Concurrent idempotent registration"
        first_staged_object = await make_staged_object(staging, content)
        second_staged_object = await make_staged_object(staging, content)
        first_result, second_result = await asyncio.gather(
            admit_with_independent_session(
                staging,
                project_id=project_id,
                staged_object=first_staged_object,
                idempotency_key="concurrent-idempotency-001",
            ),
            admit_with_independent_session(
                staging,
                project_id=project_id,
                staged_object=second_staged_object,
                idempotency_key="concurrent-idempotency-001",
            ),
        )
        assert first_result.id == second_result.id
        assert first_result.request_fingerprint == second_result.request_fingerprint
        async with AsyncSessionFactory() as session:
            operation_count = await session.scalar(
                select(func.count())
                .select_from(FileRegistrationOperation)
                .where(
                    FileRegistrationOperation.project_id == project_id,
                    FileRegistrationOperation.idempotency_key == "concurrent-idempotency-001",
                )
            )
        assert operation_count == 1
    finally:
        await cleanup_committed_projects(workspace_id, project_ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_admission_cannot_claim_staging_object_twice(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(2)
    try:
        staging = LocalDurableStaging(tmp_path / "staging")
        staged_object = await make_staged_object(
            staging,
            b"One staging object across independent projects",
        )
        results = await asyncio.gather(
            admit_with_independent_session(
                staging,
                project_id=project_ids[0],
                staged_object=staged_object,
                idempotency_key="concurrent-staging-project-a",
            ),
            admit_with_independent_session(
                staging,
                project_id=project_ids[1],
                staged_object=staged_object,
                idempotency_key="concurrent-staging-project-b",
            ),
            return_exceptions=True,
        )
        successful_operations = [
            result for result in results if isinstance(result, FileRegistrationOperation)
        ]
        failures = [result for result in results if isinstance(result, BaseException)]
        assert len(successful_operations) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], StagingObjectAlreadyClaimedError)
        async with AsyncSessionFactory() as session:
            operation_count = await session.scalar(
                select(func.count())
                .select_from(FileRegistrationOperation)
                .where(FileRegistrationOperation.staging_key == staged_object.staging_key)
            )
        assert operation_count == 1
    finally:
        await cleanup_committed_projects(workspace_id, project_ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_admissions_cannot_exceed_project_storage_quota(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(1)
    project_id = project_ids[0]
    staging_keys: set[str] = set()
    try:
        staging = LocalDurableStaging(tmp_path / "staging")
        staged_objects = [
            await make_staged_object(staging, b"123456"),
            await make_staged_object(staging, b"abcdef"),
        ]
        staging_keys = {staged.staging_key for staged in staged_objects}
        results = await asyncio.gather(
            *(
                admit_with_independent_session(
                    staging,
                    project_id=project_id,
                    staged_object=staged_object,
                    idempotency_key=f"quota-concurrent-{index}",
                    storage_project_quota_bytes=10,
                )
                for index, staged_object in enumerate(staged_objects)
            ),
            return_exceptions=True,
        )

        successful_operations = [
            result for result in results if isinstance(result, FileRegistrationOperation)
        ]
        failures = [result for result in results if isinstance(result, BaseException)]
        assert len(successful_operations) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], ProjectStorageQuotaExceededError)
    finally:
        await cleanup_committed_projects(workspace_id, project_ids)
        await cleanup_staging_intents(staging_keys)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_admissions_cannot_exceed_global_storage_quota(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(2)
    staging_keys: set[str] = set()
    try:
        staging = LocalDurableStaging(tmp_path / "staging")
        staged_objects = [
            await make_staged_object(staging, b"123456"),
            await make_staged_object(staging, b"abcdef"),
        ]
        staging_keys = {staged.staging_key for staged in staged_objects}
        results = await asyncio.gather(
            *(
                admit_with_independent_session(
                    staging,
                    project_id=project_id,
                    staged_object=staged_object,
                    idempotency_key=f"global-quota-concurrent-{index}",
                    storage_project_quota_bytes=10,
                    storage_total_quota_bytes=10,
                )
                for index, (project_id, staged_object) in enumerate(
                    zip(project_ids, staged_objects, strict=True)
                )
            ),
            return_exceptions=True,
        )

        successful_operations = [
            result for result in results if isinstance(result, FileRegistrationOperation)
        ]
        failures = [result for result in results if isinstance(result, BaseException)]
        assert len(successful_operations) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], GlobalStorageQuotaExceededError)
    finally:
        await cleanup_committed_projects(workspace_id, project_ids)
        await cleanup_staging_intents(staging_keys)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_staging_reservations_cannot_exceed_global_staging_quota(
    tmp_path: Path,
) -> None:
    staging = LocalDurableStaging(tmp_path / "staging")
    staged_objects: list[StagedObject] = []
    staging_keys: set[str] = set()
    try:
        results = await asyncio.gather(
            *(
                make_staged_object(
                    staging,
                    content,
                    max_size_bytes=6,
                    staging_quota_bytes=10,
                )
                for content in (b"123456", b"abcdef")
            ),
            return_exceptions=True,
        )
        staged_objects = [result for result in results if isinstance(result, StagedObject)]
        failures = [result for result in results if isinstance(result, BaseException)]
        staging_keys = {result.staging_key for result in staged_objects}

        assert len(staged_objects) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], StagingStorageQuotaExceededError)
        assert staged_objects[0].size_bytes == 6
        async with AsyncSessionFactory() as session:
            staging_intents = list(
                await session.scalars(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.object_key == staged_objects[0].staging_key,
                        StorageWriteIntent.object_kind.in_(
                            (
                                StorageWriteIntentObjectKind.STAGING_INCOMING,
                                StorageWriteIntentObjectKind.STAGING_READY,
                            )
                        ),
                    )
                )
            )
        assert len(staging_intents) == 2
        assert all(intent.size_bytes == 6 for intent in staging_intents)
    finally:
        await cleanup_staging_intents(staging_keys)


@pytest.mark.asyncio(loop_scope="module")
async def test_authenticated_empty_project_accepts_upload_through_registration_api(
    tmp_path: Path,
) -> None:
    workspace_id, project_ids = await create_committed_projects(1)
    project_id = project_ids[0]
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
        }
    )
    user = User(
        email=f"quota-api-{uuid4()}@example.test",
        password_hash=hash_password("quota-api-test-password"),
    )
    async with AsyncSessionFactory() as session:
        session.add(user)
        await session.flush()
        user_id = user.id
        session.add(
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=user_id,
                role=WorkspaceRole.OWNER,
            )
        )
        await session.commit()
    authorization = {"Authorization": f"Bearer {create_access_token(user_id, settings)}"}

    class RecordingStaging(LocalDurableStaging):
        def __init__(self, path: Path) -> None:
            super().__init__(path)
            self.staging_keys: list[str] = []

        async def stage(
            self,
            chunks: AsyncIterable[bytes],
            staging_key: str,
            max_size_bytes: int,
            after_publish: Callable[[StagedObject], Awaitable[None]] | None = None,
        ) -> StagedObject:
            self.staging_keys.append(staging_key)
            return await super().stage(chunks, staging_key, max_size_bytes, after_publish)

    staging = RecordingStaging(Path(settings.staging_local_path))
    original_overrides = app.dependency_overrides.copy()

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with AsyncSessionFactory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_auth_db_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_staging_backend] = lambda: staging
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=authorization,
        ) as client:
            response = await client.post(
                f"/projects/{project_id}/files",
                files={"upload": ("index.html", b"<html>ok</html>", "text/html")},
                headers={"Idempotency-Key": "empty-project-quota-admission"},
            )

        assert response.status_code == 202, response.text
    finally:
        try:
            async with AsyncSessionFactory() as session, session.begin():
                await session.execute(
                    delete(WorkspaceMembership).where(WorkspaceMembership.user_id == user_id)
                )
                await session.execute(delete(User).where(User.id == user_id))
            await cleanup_committed_projects(workspace_id, project_ids)
        finally:
            try:
                await cleanup_staging_intents(set(staging.staging_keys))
            finally:
                app.dependency_overrides.clear()
                app.dependency_overrides.update(original_overrides)
