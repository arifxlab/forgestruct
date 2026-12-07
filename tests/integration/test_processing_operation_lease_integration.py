import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_lease import (
    ProcessingLeaseLostError,
    renew_processing_lease,
)
from sqlalchemy import delete, select, update


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_processing_operation(
    operation_type: ProcessingOperationType = ProcessingOperationType.PDF_EXTRACTION,
) -> tuple[UUID, UUID, UUID, UUID]:
    workspace = Workspace(name=f"Processing Lease Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Processing Lease Project {uuid4()}",
    )
    asset = FileAsset(
        project=project,
        original_filename="document.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"processing-lease/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=operation_type,
        status=ProcessingOperationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=1,
        lease_owner="worker-current",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    async with AsyncSessionFactory() as session:
        session.add(operation)
        await session.flush()
        ids = workspace.id, project.id, asset.id, operation.id
        await session.commit()

    return ids


async def cleanup_processing_operation(
    workspace_id: UUID,
    project_id: UUID,
    file_asset_id: UUID,
    operation_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            delete(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
        )
        await session.execute(
            delete(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )
        await session.execute(delete(FileAsset).where(FileAsset.id == file_asset_id))
        await session.execute(delete(Project).where(Project.id == project_id))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest_asyncio.fixture(loop_scope="module")
async def operation_ids() -> AsyncGenerator[tuple[UUID, UUID, UUID, UUID], None]:
    ids = await create_processing_operation()
    try:
        yield ids
    finally:
        await cleanup_processing_operation(*ids)


@pytest_asyncio.fixture(loop_scope="module")
async def docx_operation_ids() -> AsyncGenerator[tuple[UUID, UUID, UUID, UUID], None]:
    ids = await create_processing_operation(ProcessingOperationType.DOCX_EXTRACTION)
    try:
        yield ids
    finally:
        await cleanup_processing_operation(*ids)


@pytest_asyncio.fixture(loop_scope="module")
async def xlsx_operation_ids() -> AsyncGenerator[tuple[UUID, UUID, UUID, UUID], None]:
    ids = await create_processing_operation(ProcessingOperationType.XLSX_EXTRACTION)
    try:
        yield ids
    finally:
        await cleanup_processing_operation(*ids)


async def load_processing_operation(operation_id: UUID) -> ProcessingOperation:
    async with AsyncSessionFactory() as session:
        operation = await session.scalar(
            select(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )
        assert operation is not None
        return operation


def make_claim(
    operation: ProcessingOperation,
    *,
    lease_owner: str | None = None,
    lease_generation: int | None = None,
    file_asset_id: UUID | None = None,
    operation_type: str | None = None,
) -> ProcessingClaim:
    assert operation.lease_owner is not None
    assert operation.lease_expires_at is not None
    return ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=(operation.file_asset_id if file_asset_id is None else file_asset_id),
        operation_type=(
            operation.operation_type.value if operation_type is None else operation_type
        ),
        attempt_count=operation.attempt_count,
        lease_generation=(
            operation.lease_generation if lease_generation is None else lease_generation
        ),
        lease_owner=operation.lease_owner if lease_owner is None else lease_owner,
        lease_expires_at=operation.lease_expires_at,
    )


async def renew_with_independent_session(
    claim: ProcessingClaim,
    *,
    lease_seconds: int,
) -> datetime:
    async with AsyncSessionFactory() as session:
        return await renew_processing_lease(
            session,
            claim,
            lease_seconds=lease_seconds,
        )


@pytest.mark.asyncio(loop_scope="module")
async def test_current_worker_can_renew_its_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    claim = make_claim(operation)

    renewed_until = await renew_with_independent_session(claim, lease_seconds=600)
    persisted_operation = await load_processing_operation(operation.id)

    assert renewed_until > claim.lease_expires_at
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_expires_at == renewed_until


@pytest.mark.asyncio(loop_scope="module")
async def test_docx_worker_can_renew_its_lease(
    docx_operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(docx_operation_ids[3])
    claim = make_claim(operation)

    renewed_until = await renew_with_independent_session(claim, lease_seconds=600)
    persisted_operation = await load_processing_operation(operation.id)

    assert renewed_until > claim.lease_expires_at
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_expires_at == renewed_until


@pytest.mark.asyncio(loop_scope="module")
async def test_xlsx_worker_can_renew_its_lease(
    xlsx_operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(xlsx_operation_ids[3])
    claim = make_claim(operation)

    renewed_until = await renew_with_independent_session(claim, lease_seconds=600)
    persisted_operation = await load_processing_operation(operation.id)

    assert renewed_until > claim.lease_expires_at
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_expires_at == renewed_until


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_renewals_succeed_without_changing_claim_ownership(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    claim = make_claim(operation)

    renewal_expiries = await asyncio.gather(
        renew_with_independent_session(claim, lease_seconds=600),
        renew_with_independent_session(claim, lease_seconds=600),
    )
    persisted_operation = await load_processing_operation(operation.id)

    assert len(renewal_expiries) == 2
    assert all(expiry > claim.lease_expires_at for expiry in renewal_expiries)
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_expires_at is not None
    assert persisted_operation.lease_expires_at >= max(renewal_expiries)


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_generation_cannot_renew_reclaimed_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    stale_claim = make_claim(operation)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation.id)
            .values(lease_generation=stale_claim.lease_generation + 1)
        )

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(stale_claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.lease_owner == stale_claim.lease_owner
    assert persisted_operation.lease_generation == stale_claim.lease_generation + 1
    assert persisted_operation.lease_expires_at == stale_claim.lease_expires_at


@pytest.mark.asyncio(loop_scope="module")
async def test_different_worker_cannot_renew_current_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    wrong_owner_claim = make_claim(operation, lease_owner="unauthorized-worker")

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(wrong_owner_claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.lease_owner == "worker-current"
    assert persisted_operation.lease_generation == wrong_owner_claim.lease_generation
    assert persisted_operation.lease_expires_at == wrong_owner_claim.lease_expires_at


@pytest.mark.asyncio(loop_scope="module")
async def test_mismatched_asset_cannot_renew_current_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    wrong_asset_claim = make_claim(operation, file_asset_id=uuid4())

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(wrong_asset_claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.file_asset_id == operation.file_asset_id
    assert persisted_operation.operation_type == operation.operation_type
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == wrong_asset_claim.lease_owner
    assert persisted_operation.lease_generation == wrong_asset_claim.lease_generation
    assert persisted_operation.lease_expires_at == wrong_asset_claim.lease_expires_at


@pytest.mark.asyncio(loop_scope="module")
async def test_mismatched_operation_type_cannot_renew_current_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    wrong_type_claim = make_claim(operation, operation_type="other_operation")

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(wrong_type_claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.file_asset_id == operation.file_asset_id
    assert persisted_operation.operation_type == operation.operation_type
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == wrong_type_claim.lease_owner
    assert persisted_operation.lease_generation == wrong_type_claim.lease_generation
    assert persisted_operation.lease_expires_at == wrong_type_claim.lease_expires_at


@pytest.mark.asyncio(loop_scope="module")
async def test_different_supported_operation_type_cannot_renew_current_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    wrong_type_claim = make_claim(
        operation,
        operation_type=ProcessingOperationType.DOCX_EXTRACTION.value,
    )

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(wrong_type_claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.operation_type == ProcessingOperationType.PDF_EXTRACTION
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == wrong_type_claim.lease_owner
    assert persisted_operation.lease_generation == wrong_type_claim.lease_generation
    assert persisted_operation.lease_expires_at == wrong_type_claim.lease_expires_at


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_lease_cannot_be_renewed(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    claim = make_claim(operation)
    expired_at = datetime.now(UTC) - timedelta(seconds=30)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation.id)
            .values(lease_expires_at=expired_at)
        )

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_expires_at == expired_at


@pytest.mark.asyncio(loop_scope="module")
async def test_non_processing_operation_cannot_be_renewed(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    operation = await load_processing_operation(operation_ids[3])
    claim = make_claim(operation)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation.id)
            .values(
                status=ProcessingOperationStatus.FAILED,
                lease_owner=None,
                lease_expires_at=None,
            )
        )

    with pytest.raises(ProcessingLeaseLostError):
        await renew_with_independent_session(claim, lease_seconds=600)

    persisted_operation = await load_processing_operation(operation.id)
    assert persisted_operation.status == ProcessingOperationStatus.FAILED
    assert persisted_operation.lease_owner is None
    assert persisted_operation.lease_expires_at is None
