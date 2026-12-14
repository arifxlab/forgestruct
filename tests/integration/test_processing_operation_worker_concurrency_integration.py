import asyncio
import hashlib
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import ProcessingOperationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services import (
    file_registration,
    processing_operation_admission,
    processing_operation_executor,
)
from backend.app.services.file_staging import StagedFile
from backend.app.services.pdf_extraction import PdfExtractionResult
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingExecutionResult,
)
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from pypdf import PdfWriter
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@dataclass(frozen=True, slots=True)
class StoredPdfOperation:
    workspace_id: UUID
    project_id: UUID
    asset_id: UUID
    operation_id: UUID
    storage_key: str
    content: bytes


@dataclass(slots=True)
class PartialStoredPdfOperation:
    workspace_id: UUID | None = None
    project_id: UUID | None = None
    asset_id: UUID | None = None
    operation_id: UUID | None = None


def build_pdf_with_marker(marker: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue() + f"\n% {marker}\n".encode()


def processing_settings(storage_root: Path) -> Settings:
    return get_settings().model_copy(
        update={
            "storage_local_path": str(storage_root),
            "processing_worker_max_attempts": 2,
            "processing_retry_initial_delay_seconds": 30,
            "processing_retry_jitter_ratio": 0.0,
        }
    )


async def create_stored_pdf_operation(
    content: bytes,
    *,
    storage_root: Path,
    staging_root: Path,
    cleanup_records: list[PartialStoredPdfOperation],
    filename: str = "worker-concurrency.pdf",
) -> StoredPdfOperation:
    cleanup_record = PartialStoredPdfOperation()
    cleanup_records.append(cleanup_record)

    staged_path = staging_root / f"{uuid4()}.pdf"
    staged_path.parent.mkdir(parents=True, exist_ok=True)
    staged_path.write_bytes(content)
    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )

    workspace_id = uuid4()
    project_id = uuid4()
    cleanup_record.workspace_id = workspace_id
    cleanup_record.project_id = project_id

    workspace = Workspace(
        id=workspace_id,
        name=f"Worker Concurrency Workspace {uuid4()}",
    )
    project = Project(
        id=project_id,
        workspace=workspace,
        name=f"Worker Concurrency Project {uuid4()}",
    )
    storage = LocalStorageBackend(storage_root)
    async with AsyncSessionFactory() as session:
        session.add(project)
        await session.flush()
        await session.commit()

        asset = await file_registration.register_staged_file(
            session,
            storage,
            staged_file,
            project_id=project_id,
            original_filename=filename,
            storage_backend="local",
            declared_media_type="application/pdf",
        )
        asset_id = asset.id
        cleanup_record.asset_id = asset_id
        storage_key = asset.storage_key

    async with AsyncSessionFactory() as session:
        operation = await processing_operation_admission.admit_pdf_extraction(
            session,
            asset_id,
        )
        operation_id = operation.id
        cleanup_record.operation_id = operation_id

    return StoredPdfOperation(
        workspace_id=workspace_id,
        project_id=project_id,
        asset_id=asset_id,
        operation_id=operation_id,
        storage_key=storage_key,
        content=content,
    )


async def cleanup_stored_pdf_operations(
    cleanup_records: Sequence[PartialStoredPdfOperation],
) -> None:
    workspace_ids = {
        record.workspace_id for record in cleanup_records if record.workspace_id is not None
    }
    project_ids = {record.project_id for record in cleanup_records if record.project_id is not None}
    asset_ids = {record.asset_id for record in cleanup_records if record.asset_id is not None}
    registration_operation_ids: set[UUID] = set()
    operation_ids = {
        record.operation_id for record in cleanup_records if record.operation_id is not None
    }

    async with AsyncSessionFactory() as session, session.begin():
        if project_ids:
            persisted_asset_ids = await session.scalars(
                select(FileAsset.id).where(FileAsset.project_id.in_(project_ids))
            )
            asset_ids.update(persisted_asset_ids)
            registration_operation_ids.update(
                await session.scalars(
                    select(FileRegistrationOperation.id).where(
                        FileRegistrationOperation.project_id.in_(project_ids)
                    )
                )
            )

        if asset_ids:
            persisted_operation_ids = await session.scalars(
                select(ProcessingOperation.id).where(
                    ProcessingOperation.file_asset_id.in_(asset_ids)
                )
            )
            operation_ids.update(persisted_operation_ids)

        if operation_ids:
            await session.execute(
                delete(ProcessingOperation).where(ProcessingOperation.id.in_(operation_ids))
            )

        if asset_ids:
            await session.execute(
                delete(StorageWriteIntent).where(StorageWriteIntent.file_asset_id.in_(asset_ids))
            )

        if registration_operation_ids:
            await session.execute(
                delete(StorageWriteIntent).where(
                    StorageWriteIntent.registration_operation_id.in_(registration_operation_ids)
                )
            )

        if asset_ids:
            await session.execute(
                delete(PdfExtraction).where(PdfExtraction.file_asset_id.in_(asset_ids))
            )
            await session.execute(delete(FileAsset).where(FileAsset.id.in_(asset_ids)))

        if registration_operation_ids:
            await session.execute(
                delete(FileRegistrationOperation).where(
                    FileRegistrationOperation.id.in_(registration_operation_ids)
                )
            )

        if project_ids:
            await session.execute(delete(Project).where(Project.id.in_(project_ids)))

        if workspace_ids:
            await session.execute(delete(Workspace).where(Workspace.id.in_(workspace_ids)))


@pytest.mark.parametrize(
    "failed_stage",
    ("staging", "registration", "after_registration", "after_admission"),
)
@pytest.mark.asyncio(loop_scope="module")
async def test_setup_failure_cleanup_removes_partial_records(
    failed_stage: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    cleanup_records: list[PartialStoredPdfOperation] = []
    original_register = file_registration.register_staged_file
    original_admit = processing_operation_admission.admit_pdf_extraction

    if failed_stage == "staging":

        def fail_staging_write(path: Path, content: bytes) -> int:
            raise RuntimeError("controlled setup failure")

        monkeypatch.setattr(Path, "write_bytes", fail_staging_write)
    elif failed_stage in {"registration", "after_registration"}:

        async def fail_registration(
            session: AsyncSession,
            storage: LocalStorageBackend,
            staged_file: StagedFile,
            *,
            project_id: UUID,
            original_filename: str,
            storage_backend: str,
            ingestion_batch_id: UUID | None = None,
            declared_media_type: str | None = None,
        ) -> FileAsset:
            if failed_stage == "after_registration":
                await original_register(
                    session,
                    storage,
                    staged_file,
                    project_id=project_id,
                    original_filename=original_filename,
                    storage_backend=storage_backend,
                    ingestion_batch_id=ingestion_batch_id,
                    declared_media_type=declared_media_type,
                )
            raise RuntimeError("controlled setup failure")

        monkeypatch.setattr(
            file_registration,
            "register_staged_file",
            fail_registration,
        )
    else:

        async def fail_admission(
            session: AsyncSession,
            asset_id: UUID,
        ) -> ProcessingOperation:
            await original_admit(session, asset_id)
            raise RuntimeError("controlled setup failure")

        monkeypatch.setattr(
            processing_operation_admission,
            "admit_pdf_extraction",
            fail_admission,
        )

    try:
        with pytest.raises(RuntimeError, match="controlled setup failure"):
            await create_stored_pdf_operation(
                build_pdf_with_marker(f"setup-failure-{failed_stage}"),
                storage_root=storage_root,
                staging_root=staging_root,
                cleanup_records=cleanup_records,
            )
    finally:
        await cleanup_stored_pdf_operations(cleanup_records)

    assert len(cleanup_records) == 1
    cleanup_record = cleanup_records[0]
    if failed_stage == "staging":
        assert cleanup_record.workspace_id is None
        assert cleanup_record.project_id is None
        assert cleanup_record.asset_id is None
        assert cleanup_record.operation_id is None
        return

    assert cleanup_record.workspace_id is not None
    assert cleanup_record.project_id is not None

    async with AsyncSessionFactory() as session:
        assert await session.get(Workspace, cleanup_record.workspace_id) is None
        assert await session.get(Project, cleanup_record.project_id) is None
        asset_count = await session.scalar(
            select(func.count())
            .select_from(FileAsset)
            .where(FileAsset.project_id == cleanup_record.project_id)
        )
        operation_count = await session.scalar(
            select(func.count())
            .select_from(ProcessingOperation)
            .join(FileAsset, ProcessingOperation.file_asset_id == FileAsset.id)
            .where(FileAsset.project_id == cleanup_record.project_id)
        )
    assert asset_count == 0
    assert operation_count == 0


@pytest.mark.asyncio(loop_scope="module")
async def test_workers_process_independent_operations_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    fixtures: list[StoredPdfOperation] = []
    cleanup_records: list[PartialStoredPdfOperation] = []
    worker_tasks: list[asyncio.Task[ProcessingExecutionResult | None]] = []
    extraction_release = asyncio.Event()
    try:
        fixtures.append(
            await create_stored_pdf_operation(
                build_pdf_with_marker("concurrent-document-one"),
                storage_root=storage_root,
                staging_root=staging_root,
                cleanup_records=cleanup_records,
                filename="worker-concurrency-one.pdf",
            )
        )
        fixtures.append(
            await create_stored_pdf_operation(
                build_pdf_with_marker("concurrent-document-two"),
                storage_root=storage_root,
                staging_root=staging_root,
                cleanup_records=cleanup_records,
                filename="worker-concurrency-two.pdf",
            )
        )

        entered_extraction = {fixture.asset_id: asyncio.Event() for fixture in fixtures}
        extraction_calls = {fixture.asset_id: 0 for fixture in fixtures}
        original_extract = processing_operation_executor.extract_file_asset_pdf

        async def gated_extract(
            session: AsyncSession,
            asset_id: UUID,
            settings: Settings,
        ) -> PdfExtractionResult:
            extraction_calls[asset_id] += 1
            entered_extraction[asset_id].set()
            await extraction_release.wait()
            return await original_extract(session, asset_id, settings)

        monkeypatch.setattr(
            processing_operation_executor,
            "extract_file_asset_pdf",
            gated_extract,
        )
        settings = processing_settings(storage_root)
        workers = [
            ProcessingOperationWorker(
                AsyncSessionFactory,
                settings,
                worker_id=f"worker-concurrency-{index}",
            )
            for index in range(len(fixtures))
        ]
        worker_tasks = [asyncio.create_task(worker.run_once()) for worker in workers]

        await asyncio.wait_for(
            asyncio.gather(*(event.wait() for event in entered_extraction.values())),
            timeout=20,
        )
        assert all(calls == 1 for calls in extraction_calls.values())

        extraction_release.set()
        results = await asyncio.wait_for(
            asyncio.gather(*worker_tasks),
            timeout=20,
        )

        assert all(result is not None for result in results)
        assert all(
            result.outcome == ProcessingExecutionOutcome.COMPLETED
            for result in results
            if result is not None
        )
        assert {result.operation_id for result in results if result is not None} == {
            fixture.operation_id for fixture in fixtures
        }
        assert extraction_calls == {fixture.asset_id: 1 for fixture in fixtures}

        async with AsyncSessionFactory() as session:
            for fixture in fixtures:
                operation = await session.get(
                    ProcessingOperation,
                    fixture.operation_id,
                )
                extraction_count = await session.scalar(
                    select(func.count())
                    .select_from(PdfExtraction)
                    .where(PdfExtraction.file_asset_id == fixture.asset_id)
                )
                assert operation is not None
                assert operation.status == ProcessingOperationStatus.COMPLETED
                assert extraction_count == 1
    finally:
        extraction_release.set()
        for task in worker_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*worker_tasks, return_exceptions=True)
        if cleanup_records:
            await cleanup_stored_pdf_operations(cleanup_records)


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_success_cannot_complete_after_lease_reclaim(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    fixtures: list[StoredPdfOperation] = []
    cleanup_records: list[PartialStoredPdfOperation] = []
    worker_tasks: list[asyncio.Task[ProcessingExecutionResult | None]] = []
    release_worker_a = asyncio.Event()
    release_worker_b = asyncio.Event()
    worker_a_entered = asyncio.Event()
    worker_b_entered = asyncio.Event()
    try:
        fixtures.append(
            await create_stored_pdf_operation(
                build_pdf_with_marker("stale-success-document"),
                storage_root=storage_root,
                staging_root=staging_root,
                cleanup_records=cleanup_records,
            )
        )
        fixture = fixtures[0]
        extraction_calls = 0
        original_extract = processing_operation_executor.extract_file_asset_pdf

        async def gated_extract(
            session: AsyncSession,
            asset_id: UUID,
            settings: Settings,
        ) -> PdfExtractionResult:
            nonlocal extraction_calls
            extraction_calls += 1
            if extraction_calls == 1:
                worker_a_entered.set()
                await release_worker_a.wait()
            elif extraction_calls == 2:
                worker_b_entered.set()
                await release_worker_b.wait()
            else:
                raise AssertionError("Unexpected extraction call.")
            return await original_extract(session, asset_id, settings)

        monkeypatch.setattr(
            processing_operation_executor,
            "extract_file_asset_pdf",
            gated_extract,
        )
        settings = processing_settings(storage_root).model_copy(
            update={
                "processing_worker_lease_seconds": 3600,
                "processing_worker_lease_renewal_seconds": 1800,
            }
        )
        worker_a = ProcessingOperationWorker(
            AsyncSessionFactory,
            settings,
            worker_id="worker-stale-success-a",
        )
        worker_b = ProcessingOperationWorker(
            AsyncSessionFactory,
            settings,
            worker_id="worker-stale-success-b",
        )

        worker_a_task = asyncio.create_task(worker_a.run_once())
        worker_tasks.append(worker_a_task)
        await asyncio.wait_for(worker_a_entered.wait(), timeout=20)

        async with AsyncSessionFactory() as session:
            first_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
        assert first_operation is not None
        assert first_operation.status == ProcessingOperationStatus.PROCESSING
        assert first_operation.lease_owner == "worker-stale-success-a"
        first_generation = first_operation.lease_generation

        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == fixture.operation_id)
                .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
            )

        worker_b_task = asyncio.create_task(worker_b.run_once())
        worker_tasks.append(worker_b_task)
        await asyncio.wait_for(worker_b_entered.wait(), timeout=20)

        async with AsyncSessionFactory() as session:
            reclaimed_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
        assert reclaimed_operation is not None
        assert reclaimed_operation.status == ProcessingOperationStatus.PROCESSING
        assert reclaimed_operation.lease_owner == "worker-stale-success-b"
        assert reclaimed_operation.lease_generation > first_generation
        reclaimed_generation = reclaimed_operation.lease_generation

        release_worker_a.set()
        result_a = await asyncio.wait_for(worker_a_task, timeout=20)
        assert result_a is not None
        assert result_a.outcome == ProcessingExecutionOutcome.LEASE_LOST

        async with AsyncSessionFactory() as session:
            after_stale_completion = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
            extraction_count = await session.scalar(
                select(func.count())
                .select_from(PdfExtraction)
                .where(PdfExtraction.file_asset_id == fixture.asset_id)
            )
        assert after_stale_completion is not None
        assert after_stale_completion.status == ProcessingOperationStatus.PROCESSING
        assert after_stale_completion.lease_owner == "worker-stale-success-b"
        assert after_stale_completion.lease_generation == reclaimed_generation
        assert after_stale_completion.last_error_code is None
        assert extraction_count == 0

        release_worker_b.set()
        result_b = await asyncio.wait_for(worker_b_task, timeout=20)
        assert result_b is not None
        assert result_b.outcome == ProcessingExecutionOutcome.COMPLETED
        assert extraction_calls == 2

        async with AsyncSessionFactory() as session:
            completed_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
            extraction_count = await session.scalar(
                select(func.count())
                .select_from(PdfExtraction)
                .where(PdfExtraction.file_asset_id == fixture.asset_id)
            )
        assert completed_operation is not None
        assert completed_operation.status == ProcessingOperationStatus.COMPLETED
        assert completed_operation.lease_owner is None
        assert completed_operation.lease_generation == reclaimed_generation
        assert extraction_count == 1
    finally:
        release_worker_a.set()
        release_worker_b.set()
        for task in worker_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*worker_tasks, return_exceptions=True)
        if cleanup_records:
            await cleanup_stored_pdf_operations(cleanup_records)


@pytest.mark.asyncio(loop_scope="module")
async def test_stale_failure_cannot_fail_after_lease_reclaim(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    fixtures: list[StoredPdfOperation] = []
    cleanup_records: list[PartialStoredPdfOperation] = []
    worker_tasks: list[asyncio.Task[ProcessingExecutionResult | None]] = []
    release_worker_a = asyncio.Event()
    release_worker_b = asyncio.Event()
    worker_a_entered = asyncio.Event()
    worker_b_entered = asyncio.Event()
    try:
        fixtures.append(
            await create_stored_pdf_operation(
                build_pdf_with_marker("stale-failure-document"),
                storage_root=storage_root,
                staging_root=staging_root,
                cleanup_records=cleanup_records,
            )
        )
        fixture = fixtures[0]
        extraction_calls = 0
        original_extract = processing_operation_executor.extract_file_asset_pdf

        async def gated_extract(
            session: AsyncSession,
            asset_id: UUID,
            settings: Settings,
        ) -> PdfExtractionResult:
            nonlocal extraction_calls
            extraction_calls += 1
            if extraction_calls == 1:
                worker_a_entered.set()
                await release_worker_a.wait()
                raise RuntimeError("controlled stale extraction failure")
            if extraction_calls == 2:
                worker_b_entered.set()
                await release_worker_b.wait()
                return await original_extract(session, asset_id, settings)
            raise AssertionError("Unexpected extraction call.")

        monkeypatch.setattr(
            processing_operation_executor,
            "extract_file_asset_pdf",
            gated_extract,
        )
        settings = processing_settings(storage_root).model_copy(
            update={
                "processing_worker_lease_seconds": 3600,
                "processing_worker_lease_renewal_seconds": 1800,
            }
        )
        worker_a = ProcessingOperationWorker(
            AsyncSessionFactory,
            settings,
            worker_id="worker-stale-failure-a",
        )
        worker_b = ProcessingOperationWorker(
            AsyncSessionFactory,
            settings,
            worker_id="worker-stale-failure-b",
        )

        worker_a_task = asyncio.create_task(worker_a.run_once())
        worker_tasks.append(worker_a_task)
        await asyncio.wait_for(worker_a_entered.wait(), timeout=20)

        async with AsyncSessionFactory() as session:
            first_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
        assert first_operation is not None
        assert first_operation.status == ProcessingOperationStatus.PROCESSING
        assert first_operation.lease_owner == "worker-stale-failure-a"
        first_generation = first_operation.lease_generation

        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == fixture.operation_id)
                .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
            )

        worker_b_task = asyncio.create_task(worker_b.run_once())
        worker_tasks.append(worker_b_task)
        await asyncio.wait_for(worker_b_entered.wait(), timeout=20)

        async with AsyncSessionFactory() as session:
            reclaimed_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
        assert reclaimed_operation is not None
        assert reclaimed_operation.status == ProcessingOperationStatus.PROCESSING
        assert reclaimed_operation.lease_owner == "worker-stale-failure-b"
        assert reclaimed_operation.lease_generation > first_generation
        reclaimed_generation = reclaimed_operation.lease_generation

        release_worker_a.set()
        result_a = await asyncio.wait_for(worker_a_task, timeout=20)
        assert result_a is not None
        assert result_a.outcome == ProcessingExecutionOutcome.LEASE_LOST

        async with AsyncSessionFactory() as session:
            after_stale_failure = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
            extraction_count = await session.scalar(
                select(func.count())
                .select_from(PdfExtraction)
                .where(PdfExtraction.file_asset_id == fixture.asset_id)
            )
        assert after_stale_failure is not None
        assert after_stale_failure.status == ProcessingOperationStatus.PROCESSING
        assert after_stale_failure.lease_owner == "worker-stale-failure-b"
        assert after_stale_failure.lease_generation == reclaimed_generation
        assert after_stale_failure.last_error_code is None
        assert after_stale_failure.last_error is None
        assert extraction_count == 0

        release_worker_b.set()
        result_b = await asyncio.wait_for(worker_b_task, timeout=20)
        assert result_b is not None
        assert result_b.outcome == ProcessingExecutionOutcome.COMPLETED
        assert extraction_calls == 2

        async with AsyncSessionFactory() as session:
            completed_operation = await session.get(
                ProcessingOperation,
                fixture.operation_id,
            )
            extraction_count = await session.scalar(
                select(func.count())
                .select_from(PdfExtraction)
                .where(PdfExtraction.file_asset_id == fixture.asset_id)
            )
        assert completed_operation is not None
        assert completed_operation.status == ProcessingOperationStatus.COMPLETED
        assert completed_operation.lease_owner is None
        assert completed_operation.lease_generation == reclaimed_generation
        assert extraction_count == 1
    finally:
        release_worker_a.set()
        release_worker_b.set()
        for task in worker_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*worker_tasks, return_exceptions=True)
        if cleanup_records:
            await cleanup_stored_pdf_operations(cleanup_records)
