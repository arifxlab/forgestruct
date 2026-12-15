import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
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
from backend.app.services.processing_operation_claim import (
    ProcessingClaimConfigurationError,
    claim_next_processing_operation,
)
from sqlalchemy import delete, func, select, update


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@dataclass(slots=True)
class PartialFileAssetFixture:
    workspace_id: UUID | None = None
    project_id: UUID | None = None
    asset_id: UUID | None = None
    operation_id: UUID | None = None


async def create_file_asset(
    cleanup_record: PartialFileAssetFixture | None = None,
) -> tuple[UUID, UUID, UUID]:
    workspace_id = uuid4()
    if cleanup_record is not None:
        cleanup_record.workspace_id = workspace_id
    workspace = Workspace(name=f"Processing Claim Workspace {uuid4()}")
    workspace.id = workspace_id

    project_id = uuid4()
    if cleanup_record is not None:
        cleanup_record.project_id = project_id
    project = Project(
        id=project_id,
        workspace=workspace,
        name=f"Processing Claim Project {uuid4()}",
    )
    asset_id = uuid4()
    if cleanup_record is not None:
        cleanup_record.asset_id = asset_id
    asset = FileAsset(
        id=asset_id,
        project=project,
        original_filename="document.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"processing-claim/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )

    async with AsyncSessionFactory() as session:
        session.add(asset)
        await session.flush()
        asset_id = asset.id
        await session.commit()

    return workspace_id, project_id, asset_id


async def create_operation(
    file_asset_id: UUID,
    cleanup_record: PartialFileAssetFixture | None = None,
) -> UUID:
    operation_id = uuid4()
    if cleanup_record is not None:
        cleanup_record.operation_id = operation_id
    operation = ProcessingOperation(
        id=operation_id,
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
    )
    async with AsyncSessionFactory() as session:
        session.add(operation)
        await session.flush()
        operation_id = operation.id
        await session.commit()
    return operation_id


async def cleanup_file_asset(
    workspace_id: UUID | None,
    project_id: UUID | None,
    asset_id: UUID | None,
    operation_id: UUID | None = None,
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        if operation_id is not None:
            await session.execute(
                delete(ProcessingOperation).where(ProcessingOperation.id == operation_id)
            )
        if asset_id is not None:
            await session.execute(
                delete(ProcessingOperation).where(ProcessingOperation.file_asset_id == asset_id)
            )
            await session.execute(
                delete(PdfExtraction).where(PdfExtraction.file_asset_id == asset_id)
            )
            await session.execute(delete(FileAsset).where(FileAsset.id == asset_id))
        if project_id is not None:
            await session.execute(delete(Project).where(Project.id == project_id))
        if workspace_id is not None:
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


async def claim(worker_id: str) -> ProcessingClaim | None:
    async with AsyncSessionFactory() as session:
        return await claim_next_processing_operation(
            session,
            worker_id=worker_id,
            lease_seconds=60,
        )


@pytest.mark.parametrize(
    ("worker_id", "lease_seconds", "max_attempts"),
    [
        ("", 60, 8),
        ("w" * 151, 60, 8),
        ("worker", 0, 8),
        ("worker", True, 8),
        ("worker", 60, 0),
        ("worker", 60, True),
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_rejects_invalid_claim_configuration(
    worker_id: str,
    lease_seconds: int,
    max_attempts: int,
) -> None:
    async with AsyncSessionFactory() as session:
        with pytest.raises(ProcessingClaimConfigurationError):
            await claim_next_processing_operation(
                session,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                settings=get_settings().model_copy(
                    update={"processing_worker_max_attempts": max_attempts}
                ),
            )


async def create_concurrent_operations(count: int) -> list[tuple[UUID, UUID, UUID]]:
    fixtures = []
    for _ in range(count):
        fixture = await create_file_asset()
        await create_operation(fixture[2])
        fixtures.append(fixture)
    return fixtures


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_workers_claim_distinct_operations() -> None:
    fixtures = await create_concurrent_operations(2)
    try:
        first, second = await asyncio.gather(
            claim("concurrent-worker-a"),
            claim("concurrent-worker-b"),
        )
        assert first is not None
        assert second is not None
        assert first.operation_id != second.operation_id
        assert {first.file_asset_id, second.file_asset_id} == {fixture[2] for fixture in fixtures}
        assert first.lease_generation == 1
        assert second.lease_generation == 1
    finally:
        for fixture in fixtures:
            await cleanup_file_asset(*fixture)


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_lease_is_reclaimed_with_new_generation() -> None:
    fixture = await create_file_asset()
    operation_id = await create_operation(fixture[2])
    try:
        first_claim = await claim("processing-worker-a")
        assert first_claim is not None
        assert first_claim.operation_id == operation_id

        expired_at = datetime.now(UTC) - timedelta(minutes=1)
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == operation_id)
                .values(lease_expires_at=expired_at)
            )

        second_claim = await claim("processing-worker-b")
        assert second_claim is not None
        assert second_claim.operation_id == first_claim.operation_id
        assert second_claim.attempt_count > first_claim.attempt_count
        assert second_claim.lease_generation > first_claim.lease_generation
        assert second_claim.lease_owner == "processing-worker-b"
        assert second_claim.lease_expires_at > datetime.now(UTC)
        async with AsyncSessionFactory() as session:
            recovered_operation = await session.scalar(
                select(ProcessingOperation).where(ProcessingOperation.id == operation_id)
            )
        assert recovered_operation is not None
        assert recovered_operation.recovery_count == 1
        assert recovered_operation.last_recovered_at is not None
    finally:
        await cleanup_file_asset(*fixture)


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_max_attempt_lease_needs_attention() -> None:
    target_cleanup = PartialFileAssetFixture()
    unrelated_cleanup = PartialFileAssetFixture()
    try:
        target_fixture = await create_file_asset(target_cleanup)
        target_operation_id = await create_operation(target_fixture[2], target_cleanup)
        unrelated_fixture = await create_file_asset(unrelated_cleanup)
        unrelated_operation_id = await create_operation(unrelated_fixture[2], unrelated_cleanup)

        max_attempts = get_settings().processing_worker_max_attempts
        target_claim = await claim("processing-worker-a")
        assert target_claim is not None
        assert target_claim.operation_id == target_operation_id

        unrelated_claim = await claim("processing-worker-b")
        assert unrelated_claim is not None
        assert unrelated_claim.operation_id == unrelated_operation_id

        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == target_operation_id)
                .values(
                    attempt_count=max_attempts,
                    lease_expires_at=func.clock_timestamp() - timedelta(minutes=1),
                )
            )

        next_claim = await claim("processing-worker-c")

        assert next_claim is None
        async with AsyncSessionFactory() as session:
            target = await session.scalar(
                select(ProcessingOperation).where(ProcessingOperation.id == target_operation_id)
            )
            unrelated = await session.scalar(
                select(ProcessingOperation).where(ProcessingOperation.id == unrelated_operation_id)
            )

        assert target is not None
        assert target.status == ProcessingOperationStatus.NEEDS_ATTENTION
        assert target.attempt_count == max_attempts
        assert target.last_attempt_started_at is not None
        assert target.last_attempt_finished_at is not None
        assert target.lease_generation == target_claim.lease_generation + 1
        assert target.lease_owner is None
        assert target.lease_expires_at is None
        assert target.next_attempt_at is None
        assert target.recovery_count == 1
        assert target.last_recovered_at is not None
        assert target.last_error_code == "PROCESSING_ATTEMPTS_EXHAUSTED"

        assert unrelated is not None
        assert unrelated.status == ProcessingOperationStatus.PROCESSING
        assert unrelated.attempt_count == unrelated_claim.attempt_count
        assert unrelated.lease_generation == unrelated_claim.lease_generation
        assert unrelated.lease_owner == unrelated_claim.lease_owner
        assert unrelated.lease_expires_at == unrelated_claim.lease_expires_at
        assert unrelated.next_attempt_at is None
    finally:
        await cleanup_file_asset(
            target_cleanup.workspace_id,
            target_cleanup.project_id,
            target_cleanup.asset_id,
            target_cleanup.operation_id,
        )
        await cleanup_file_asset(
            unrelated_cleanup.workspace_id,
            unrelated_cleanup.project_id,
            unrelated_cleanup.asset_id,
            unrelated_cleanup.operation_id,
        )
