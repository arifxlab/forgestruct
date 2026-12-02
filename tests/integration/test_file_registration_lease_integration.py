from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.db.session import dispose_database_engine
from backend.app.models.enums import FileRegistrationStatus
from backend.app.models.file_asset import FileAsset  # noqa: F401
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch  # noqa: F401
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_lease import (
    RegistrationLeaseLostError,
    renew_registration_lease,
)
from backend.app.services.registration_claim import RegistrationClaim
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_project(session: AsyncSession) -> Project:
    workspace = Workspace(name=f"Lease Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Lease Project {uuid4()}",
    )
    session.add(project)
    await session.flush()
    await session.commit()
    return project


async def create_processing_operation(
    session: AsyncSession,
    project: Project,
    *,
    lease_owner: str = "worker-current",
    lease_generation: int = 1,
    lease_expires_at: datetime | None = None,
    status: FileRegistrationStatus = FileRegistrationStatus.PROCESSING,
) -> FileRegistrationOperation:
    if status == FileRegistrationStatus.PROCESSING and lease_expires_at is None:
        lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)

    operation = FileRegistrationOperation(
        project_id=project.id,
        status=status,
        idempotency_key=f"lease-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=str(uuid4()),
        original_filename="lease-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        attempt_count=1,
        lease_generation=lease_generation,
        lease_owner=lease_owner if status == FileRegistrationStatus.PROCESSING else None,
        lease_expires_at=(
            lease_expires_at if status == FileRegistrationStatus.PROCESSING else None
        ),
    )
    session.add(operation)
    await session.flush()
    await session.commit()
    return operation


def make_claim(
    operation: FileRegistrationOperation,
    *,
    lease_owner: str | None = None,
    lease_generation: int | None = None,
) -> RegistrationClaim:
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
        lease_generation=(
            operation.lease_generation if lease_generation is None else lease_generation
        ),
        lease_owner=(operation.lease_owner if lease_owner is None else lease_owner),
        lease_expires_at=operation.lease_expires_at,
    )


@pytest.mark.asyncio
async def test_current_worker_can_renew_its_lease(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(db_session, project)
    claim = make_claim(operation)

    previous_expiry = operation.lease_expires_at

    renewed_until = await renew_registration_lease(
        db_session,
        claim,
        lease_seconds=180,
    )

    assert renewed_until > previous_expiry

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PROCESSING
    assert operation.lease_generation == claim.lease_generation
    assert operation.lease_owner == claim.lease_owner
    assert operation.lease_expires_at == renewed_until


@pytest.mark.asyncio
async def test_stale_generation_cannot_renew_reclaimed_lease(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        lease_owner="replacement-worker",
        lease_generation=2,
    )
    stale_claim = make_claim(
        operation,
        lease_owner="previous-worker",
        lease_generation=1,
    )

    current_expiry = operation.lease_expires_at

    with pytest.raises(RegistrationLeaseLostError):
        await renew_registration_lease(
            db_session,
            stale_claim,
            lease_seconds=180,
        )

    await db_session.refresh(operation)

    assert operation.lease_generation == 2
    assert operation.lease_owner == "replacement-worker"
    assert operation.lease_expires_at == current_expiry


@pytest.mark.asyncio
async def test_different_worker_cannot_renew_current_lease(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(db_session, project)
    wrong_owner_claim = make_claim(
        operation,
        lease_owner="unauthorized-worker",
    )

    current_expiry = operation.lease_expires_at

    with pytest.raises(RegistrationLeaseLostError):
        await renew_registration_lease(
            db_session,
            wrong_owner_claim,
            lease_seconds=180,
        )

    await db_session.refresh(operation)

    assert operation.lease_owner == "worker-current"
    assert operation.lease_expires_at == current_expiry


@pytest.mark.asyncio
async def test_expired_lease_cannot_be_renewed(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    claim = make_claim(operation)

    expired_at = operation.lease_expires_at

    with pytest.raises(RegistrationLeaseLostError):
        await renew_registration_lease(
            db_session,
            claim,
            lease_seconds=180,
        )

    await db_session.refresh(operation)

    assert operation.lease_owner == claim.lease_owner
    assert operation.lease_expires_at == expired_at


@pytest.mark.asyncio
async def test_non_processing_operation_cannot_be_renewed(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        status=FileRegistrationStatus.PENDING,
    )
    claim = make_claim(
        operation,
        lease_owner="worker-current",
        lease_generation=1,
    )

    with pytest.raises(RegistrationLeaseLostError):
        await renew_registration_lease(
            db_session,
            claim,
            lease_seconds=180,
        )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PENDING
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
