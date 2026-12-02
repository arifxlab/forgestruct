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
from backend.app.services.file_registration_failure import (
    RegistrationFailureDisposition,
    RegistrationFailureLeaseLostError,
    transition_registration_failure,
)
from backend.app.services.registration_claim import RegistrationClaim
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_project(session: AsyncSession) -> Project:
    workspace = Workspace(name=f"Failure Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Failure Project {uuid4()}",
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
    attempt_count: int = 1,
    lease_expires_at: datetime | None = None,
) -> FileRegistrationOperation:
    if lease_expires_at is None:
        lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)

    operation = FileRegistrationOperation(
        project_id=project.id,
        status=FileRegistrationStatus.PROCESSING,
        idempotency_key=f"failure-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=str(uuid4()),
        original_filename="failure-test.pdf",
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
    attempt_count: int | None = None,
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
        attempt_count=(operation.attempt_count if attempt_count is None else attempt_count),
        lease_generation=(
            operation.lease_generation if lease_generation is None else lease_generation
        ),
        lease_owner=(operation.lease_owner if lease_owner is None else lease_owner),
        lease_expires_at=operation.lease_expires_at,
    )


async def apply_failure(
    session: AsyncSession,
    claim: RegistrationClaim,
    disposition: RegistrationFailureDisposition,
):
    return await transition_registration_failure(
        session,
        claim,
        disposition=disposition,
        error_code="TEST_FAILURE",
        error_message="Controlled integration-test failure",
        max_attempts=8,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.0,
    )


@pytest.mark.asyncio
async def test_retryable_failure_schedules_retry(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(db_session, project)
    claim = make_claim(operation)

    result = await apply_failure(
        db_session,
        claim,
        RegistrationFailureDisposition.RETRYABLE,
    )

    await db_session.refresh(operation)

    assert result.status == FileRegistrationStatus.RETRY_WAIT
    assert result.next_attempt_at is not None
    assert operation.status == FileRegistrationStatus.RETRY_WAIT
    assert operation.next_attempt_at == result.next_attempt_at
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.last_error_code == "TEST_FAILURE"
    assert operation.last_error == "Controlled integration-test failure"


@pytest.mark.asyncio
async def test_permanent_failure_moves_to_failed(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(db_session, project)

    result = await apply_failure(
        db_session,
        make_claim(operation),
        RegistrationFailureDisposition.PERMANENT,
    )

    await db_session.refresh(operation)

    assert result.status == FileRegistrationStatus.FAILED
    assert result.next_attempt_at is None
    assert operation.status == FileRegistrationStatus.FAILED
    assert operation.next_attempt_at is None
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None


@pytest.mark.asyncio
async def test_integrity_failure_requires_attention(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(db_session, project)

    result = await apply_failure(
        db_session,
        make_claim(operation),
        RegistrationFailureDisposition.INTEGRITY,
    )

    await db_session.refresh(operation)

    assert result.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert result.next_attempt_at is None
    assert operation.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert operation.next_attempt_at is None
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None


@pytest.mark.asyncio
async def test_exhausted_attempts_require_attention(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        attempt_count=8,
    )

    result = await apply_failure(
        db_session,
        make_claim(operation),
        RegistrationFailureDisposition.RETRYABLE,
    )

    await db_session.refresh(operation)

    assert result.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert result.next_attempt_at is None
    assert operation.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert operation.next_attempt_at is None


@pytest.mark.parametrize(
    ("claim_owner", "claim_generation"),
    [
        ("worker-previous", 1),
        ("worker-current", 1),
    ],
)
@pytest.mark.asyncio
async def test_stale_worker_cannot_transition_failure(
    db_session: AsyncSession,
    claim_owner: str,
    claim_generation: int,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        lease_owner="worker-current",
        lease_generation=2,
    )
    stale_claim = make_claim(
        operation,
        lease_owner=claim_owner,
        lease_generation=claim_generation,
    )

    with pytest.raises(RegistrationFailureLeaseLostError):
        await apply_failure(
            db_session,
            stale_claim,
            RegistrationFailureDisposition.RETRYABLE,
        )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PROCESSING
    assert operation.lease_owner == "worker-current"
    assert operation.lease_generation == 2


@pytest.mark.asyncio
async def test_expired_lease_cannot_transition_failure(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=10),
    )

    with pytest.raises(RegistrationFailureLeaseLostError):
        await apply_failure(
            db_session,
            make_claim(operation),
            RegistrationFailureDisposition.RETRYABLE,
        )

    await db_session.refresh(operation)

    assert operation.status == FileRegistrationStatus.PROCESSING
    assert operation.lease_owner == "worker-current"


@pytest.mark.asyncio
async def test_retry_delay_uses_claim_attempt_number(
    db_session: AsyncSession,
) -> None:
    project = await create_project(db_session)
    operation = await create_processing_operation(
        db_session,
        project,
        attempt_count=3,
    )

    result = await apply_failure(
        db_session,
        make_claim(operation),
        RegistrationFailureDisposition.RETRYABLE,
    )

    assert result.next_attempt_at is not None

    database_now = await db_session.scalar(select(func.clock_timestamp()))

    assert database_now is not None
    expected_delay = timedelta(seconds=20)

    assert database_now + expected_delay - timedelta(seconds=2) <= result.next_attempt_at
    assert result.next_attempt_at <= database_now + expected_delay + timedelta(seconds=2)
