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
from backend.app.services.pdf_extraction import (
    PdfExtractionResult,
    PdfMetadata,
    PdfPageText,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionAlreadyExistsError,
    ProcessingCompletionAssetNotAvailableError,
    ProcessingCompletionAssetNotFoundError,
    ProcessingCompletionLeaseLostError,
    ProcessingCompletionTransactionError,
    complete_processing_operation,
)
from backend.app.services.processing_operation_failure import (
    ProcessingFailureDisposition,
    ProcessingFailureLeaseLostError,
    transition_processing_failure,
)
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_processing_operation(
    *,
    status: ProcessingOperationStatus = ProcessingOperationStatus.PROCESSING,
) -> tuple[UUID, UUID, UUID, UUID]:
    workspace = Workspace(name=f"Processing Completion Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Processing Completion Project {uuid4()}",
    )
    asset = FileAsset(
        project=project,
        original_filename="document.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"processing-completion/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=status,
        attempt_count=1 if status == ProcessingOperationStatus.PROCESSING else 0,
        lease_generation=1 if status == ProcessingOperationStatus.PROCESSING else 0,
        lease_owner="worker-current" if status == ProcessingOperationStatus.PROCESSING else None,
        lease_expires_at=(
            datetime.now(UTC) + timedelta(minutes=5)
            if status == ProcessingOperationStatus.PROCESSING
            else None
        ),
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


async def load_processing_operation(operation_id: UUID) -> ProcessingOperation:
    async with AsyncSessionFactory() as session:
        operation = await session.scalar(
            select(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )
        assert operation is not None
        return operation


async def claim_operation(worker_id: str) -> ProcessingClaim | None:
    async with AsyncSessionFactory() as session:
        return await claim_next_processing_operation(
            session,
            worker_id=worker_id,
            lease_seconds=60,
        )


def make_claim(
    operation: ProcessingOperation,
    *,
    lease_owner: str | None = None,
    lease_generation: int | None = None,
) -> ProcessingClaim:
    assert operation.lease_owner is not None
    assert operation.lease_expires_at is not None
    return ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=operation.file_asset_id,
        operation_type=operation.operation_type.value,
        attempt_count=operation.attempt_count,
        lease_generation=(
            operation.lease_generation if lease_generation is None else lease_generation
        ),
        lease_owner=operation.lease_owner if lease_owner is None else lease_owner,
        lease_expires_at=operation.lease_expires_at,
    )


def make_extraction_result(
    pages: tuple[PdfPageText, ...] | None = None,
) -> PdfExtractionResult:
    extraction_pages = pages or (
        PdfPageText(page_number=1, text="First integration page."),
        PdfPageText(page_number=2, text="Second integration page."),
    )
    return PdfExtractionResult(
        metadata=PdfMetadata(
            title="Processing Completion Integration",
            author="ForgeStruct",
            subject="Completion persistence",
            creator="Integration test",
            producer="pytest",
        ),
        page_count=len(extraction_pages),
        pages=extraction_pages,
    )


async def assert_operation_lease_preserved(
    operation_id: UUID,
    claim: ProcessingClaim,
) -> ProcessingOperation:
    persisted_operation = await load_processing_operation(operation_id)
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_generation == claim.lease_generation
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_expires_at == claim.lease_expires_at
    return persisted_operation


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_persists_metadata_pages_and_completes_operation(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, file_asset_id, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)

    async with AsyncSessionFactory() as session:
        await complete_processing_operation(session, claim, make_extraction_result())

    async with AsyncSessionFactory() as session:
        extraction = await session.scalar(
            select(PdfExtraction)
            .options(selectinload(PdfExtraction.pages))
            .where(PdfExtraction.file_asset_id == file_asset_id)
        )
        completed_operation = await session.scalar(
            select(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )

    assert extraction is not None
    assert extraction.title == "Processing Completion Integration"
    assert extraction.author == "ForgeStruct"
    assert extraction.subject == "Completion persistence"
    assert extraction.creator == "Integration test"
    assert extraction.producer == "pytest"
    assert extraction.page_count == 2
    assert [(page.page_number, page.text) for page in extraction.pages] == [
        (1, "First integration page."),
        (2, "Second integration page."),
    ]
    assert completed_operation is not None
    assert completed_operation.status == ProcessingOperationStatus.COMPLETED
    assert completed_operation.lease_owner is None
    assert completed_operation.lease_expires_at is None


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_worker_cannot_complete_or_fail_after_lease_recovery() -> None:
    ids = await create_processing_operation(status=ProcessingOperationStatus.PENDING)
    _, _, file_asset_id, operation_id = ids
    try:
        worker_a_claim = await claim_operation("completion-worker-a")
        assert worker_a_claim is not None
        assert worker_a_claim.operation_id == operation_id

        expired_at = datetime.now(UTC) - timedelta(minutes=1)
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == operation_id)
                .values(lease_expires_at=expired_at)
            )

        worker_b_claim = await claim_operation("completion-worker-b")
        assert worker_b_claim is not None
        assert worker_b_claim.operation_id == worker_a_claim.operation_id
        assert worker_b_claim.attempt_count > worker_a_claim.attempt_count
        assert worker_b_claim.lease_generation > worker_a_claim.lease_generation
        assert worker_b_claim.lease_owner == "completion-worker-b"
        assert worker_b_claim.lease_expires_at > datetime.now(UTC)

        with pytest.raises(ProcessingCompletionLeaseLostError):
            async with AsyncSessionFactory() as session:
                await complete_processing_operation(
                    session,
                    worker_a_claim,
                    make_extraction_result(),
                )

        with pytest.raises(ProcessingFailureLeaseLostError):
            async with AsyncSessionFactory() as session:
                await transition_processing_failure(
                    session,
                    worker_a_claim,
                    disposition=ProcessingFailureDisposition.RETRYABLE,
                    error_code="STALE_WORKER",
                    error_message="Stale worker failure attempt.",
                )

        persisted_operation = await load_processing_operation(operation_id)
        assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
        assert persisted_operation.lease_owner == worker_b_claim.lease_owner
        assert persisted_operation.lease_generation == worker_b_claim.lease_generation
        assert persisted_operation.attempt_count == worker_b_claim.attempt_count
        assert persisted_operation.lease_expires_at == worker_b_claim.lease_expires_at
        assert persisted_operation.last_error_code is None
        assert persisted_operation.last_error is None
        async with AsyncSessionFactory() as session:
            extraction = await session.scalar(
                select(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
            )
        assert extraction is None

        async with AsyncSessionFactory() as session:
            await complete_processing_operation(
                session,
                worker_b_claim,
                make_extraction_result(),
            )

        async with AsyncSessionFactory() as session:
            extraction = await session.scalar(
                select(PdfExtraction)
                .options(selectinload(PdfExtraction.pages))
                .where(PdfExtraction.file_asset_id == file_asset_id)
            )
            completed_operation = await session.get(ProcessingOperation, operation_id)

        assert extraction is not None
        assert extraction.title == "Processing Completion Integration"
        assert extraction.page_count == 2
        assert completed_operation is not None
        assert completed_operation.status == ProcessingOperationStatus.COMPLETED
    finally:
        await cleanup_processing_operation(*ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_expired_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, _, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)
    expired_at = datetime.now(UTC) - timedelta(minutes=1)

    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation_id)
            .values(lease_expires_at=expired_at)
        )

    with pytest.raises(ProcessingCompletionLeaseLostError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, make_extraction_result())

    persisted_operation = await load_processing_operation(operation_id)
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == claim.lease_owner
    assert persisted_operation.lease_expires_at == expired_at


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_wrong_lease_owner(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, _, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation, lease_owner="worker-not-owner")

    with pytest.raises(ProcessingCompletionLeaseLostError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, make_claim(operation))


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_stale_lease_generation(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, _, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation, lease_generation=operation.lease_generation - 1)

    with pytest.raises(ProcessingCompletionLeaseLostError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, make_claim(operation))


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_missing_asset_and_rolls_back_operation_update(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, file_asset_id, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)

    async with AsyncSessionFactory() as session:
        original_scalar = session.scalar

        async def delete_asset_before_lookup(statement: object, *args: object, **kwargs: object):
            column_descriptions = getattr(statement, "column_descriptions", ())
            if column_descriptions and column_descriptions[0].get("entity") is FileAsset:
                await session.execute(delete(FileAsset).where(FileAsset.id == file_asset_id))
                return None
            return await original_scalar(statement, *args, **kwargs)

        monkeypatch.setattr(session, "scalar", delete_asset_before_lookup)
        with pytest.raises(ProcessingCompletionAssetNotFoundError):
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, claim)
    async with AsyncSessionFactory() as session:
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))
        extraction = await session.scalar(
            select(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
        )
    assert asset is not None
    assert extraction is None


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_unavailable_asset_and_preserves_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, file_asset_id, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)

    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(FileAsset)
            .where(FileAsset.id == file_asset_id)
            .values(status=FileAssetStatus.REGISTERED)
        )

    with pytest.raises(ProcessingCompletionAssetNotAvailableError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, claim)
    async with AsyncSessionFactory() as session:
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))
    assert asset is not None
    assert asset.status == FileAssetStatus.REGISTERED


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_existing_extraction_and_preserves_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, file_asset_id, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)

    async with AsyncSessionFactory() as session:
        session.add(PdfExtraction(file_asset_id=file_asset_id, page_count=0))
        await session.commit()

    with pytest.raises(ProcessingCompletionAlreadyExistsError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, claim)
    async with AsyncSessionFactory() as session:
        extractions = await session.scalars(
            select(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
        )
    assert len(list(extractions)) == 1


@pytest.mark.asyncio(loop_scope="module")
async def test_failure_after_operation_update_rolls_back_status_and_preserves_lease(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, file_asset_id, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)
    duplicate_page_result = make_extraction_result(
        pages=(
            PdfPageText(page_number=1, text="First copy."),
            PdfPageText(page_number=1, text="Duplicate copy."),
        )
    )

    with pytest.raises(IntegrityError):
        async with AsyncSessionFactory() as session:
            await complete_processing_operation(session, claim, duplicate_page_result)

    await assert_operation_lease_preserved(operation_id, claim)
    async with AsyncSessionFactory() as session:
        extraction = await session.scalar(
            select(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
        )
    assert extraction is None


@pytest.mark.asyncio(loop_scope="module")
async def test_completion_rejects_session_with_active_transaction(
    operation_ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    _, _, _, operation_id = operation_ids
    operation = await load_processing_operation(operation_id)
    claim = make_claim(operation)

    async with AsyncSessionFactory() as session, session.begin():
        with pytest.raises(ProcessingCompletionTransactionError):
            await complete_processing_operation(session, claim, make_extraction_result())

    await assert_operation_lease_preserved(operation_id, claim)
