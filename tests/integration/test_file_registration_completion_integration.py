from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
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
from backend.app.services.file_registration_completion import (
    RegistrationCompletionIntegrityError,
    RegistrationCompletionLeaseLostError,
    complete_file_registration,
)
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.storage.types import StoredObjectMetadata
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_project(session: AsyncSession) -> Project:
    workspace = Workspace(name=f"Completion Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Completion Project {uuid4()}",
    )
    session.add(project)
    await session.flush()
    await session.commit()
    return project


async def create_operation(
    session: AsyncSession,
    project: Project,
    *,
    status: FileRegistrationStatus = FileRegistrationStatus.PROCESSING,
    lease_expires_at: datetime | None = None,
) -> FileRegistrationOperation:
    if status == FileRegistrationStatus.PROCESSING and lease_expires_at is None:
        lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)

    operation = FileRegistrationOperation(
        project_id=project.id,
        status=status,
        idempotency_key=f"completion-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=str(uuid4()),
        original_filename="completion-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        attempt_count=1,
        lease_generation=1,
        lease_owner=("worker-current" if status == FileRegistrationStatus.PROCESSING else None),
        lease_expires_at=(
            lease_expires_at if status == FileRegistrationStatus.PROCESSING else None
        ),
    )
    session.add(operation)
    await session.flush()
    session.add_all(
        (
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
                object_key=operation.staging_key,
                registration_operation_id=operation.id,
                state=StorageWriteIntentState.PURGED,
                purged_at=datetime.now(UTC),
            ),
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_READY,
                object_key=operation.staging_key,
                registration_operation_id=operation.id,
                state=StorageWriteIntentState.PUBLISHED,
                published_at=datetime.now(UTC),
            ),
            StorageWriteIntent(
                backend=operation.storage_backend,
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=operation.storage_key,
                registration_operation_id=operation.id,
                state=StorageWriteIntentState.PUBLISHED,
                published_at=datetime.now(UTC),
            ),
        )
    )
    await session.commit()
    return operation


def make_claim(operation: FileRegistrationOperation) -> RegistrationClaim:
    return RegistrationClaim(
        operation_id=operation.id,
        project_id=operation.project_id,
        ingestion_batch_id=operation.ingestion_batch_id,
        staging_key=operation.staging_key,
        original_filename=operation.original_filename,
        original_extension=operation.original_extension,
        declared_media_type=operation.declared_media_type,
        size_bytes=operation.size_bytes,
        sha256=operation.sha256,
        storage_backend=operation.storage_backend,
        storage_key=operation.storage_key,
        attempt_count=operation.attempt_count,
        lease_generation=operation.lease_generation,
        lease_owner=operation.lease_owner or "worker-current",
        lease_expires_at=(operation.lease_expires_at or datetime.now(UTC)),
    )


def make_verified_object(
    claim: RegistrationClaim,
) -> StoredObjectMetadata:
    return StoredObjectMetadata(
        storage_key=claim.storage_key,
        size_bytes=claim.size_bytes,
        sha256=claim.sha256,
    )


@pytest.mark.asyncio
async def test_completion_creates_available_asset_and_completes_operation(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(db_session, project)
    claim = make_claim(operation)

    asset = await complete_file_registration(
        db_session,
        claim,
        make_verified_object(claim),
    )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.COMPLETED
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.next_attempt_at is None

    assert asset.registration_operation_id == operation.id
    assert asset.project_id == project.id
    assert asset.original_filename == operation.original_filename
    assert asset.size_bytes == operation.size_bytes
    assert asset.sha256 == operation.sha256
    assert asset.storage_key == operation.storage_key
    assert asset.status == FileAssetStatus.AVAILABLE

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 1


@pytest.mark.asyncio
async def test_expired_lease_cannot_complete_registration(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(
        db_session,
        project,
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    claim = make_claim(operation)

    with pytest.raises(RegistrationCompletionLeaseLostError):
        await complete_file_registration(
            db_session,
            claim,
            make_verified_object(claim),
        )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PROCESSING
    assert operation.lease_owner == claim.lease_owner

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 0


@pytest.mark.asyncio
async def test_repeated_completion_returns_existing_asset(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(db_session, project)
    claim = make_claim(operation)
    verified_object = make_verified_object(claim)

    first_asset = await complete_file_registration(
        db_session,
        claim,
        verified_object,
    )
    second_asset = await complete_file_registration(
        db_session,
        claim,
        verified_object,
    )

    assert second_asset.id == first_asset.id

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 1


@pytest.mark.asyncio
async def test_completed_operation_without_asset_raises_integrity_error(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(
        db_session,
        project,
        status=FileRegistrationStatus.COMPLETED,
    )
    claim = make_claim(operation)

    with pytest.raises(
        RegistrationCompletionIntegrityError,
        match="no corresponding file asset",
    ):
        await complete_file_registration(
            db_session,
            claim,
            make_verified_object(claim),
        )


@pytest.mark.asyncio
async def test_asset_insert_failure_rolls_back_operation_completion(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_operation(db_session, project)
    claim = make_claim(operation)

    conflicting_asset = FileAsset(
        project_id=project.id,
        registration_operation_id=None,
        original_filename="existing-file.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=64,
        sha256="c" * 64,
        storage_backend=operation.storage_backend,
        storage_key=operation.storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(conflicting_asset)
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await complete_file_registration(
            db_session,
            claim,
            make_verified_object(claim),
        )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PROCESSING
    assert operation.lease_owner == claim.lease_owner
    assert operation.lease_generation == claim.lease_generation

    asset_count = await db_session.scalar(
        select(func.count())
        .select_from(FileAsset)
        .where(FileAsset.registration_operation_id == operation.id)
    )
    assert asset_count == 0
