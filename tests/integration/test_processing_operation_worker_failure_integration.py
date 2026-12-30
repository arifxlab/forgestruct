import asyncio
import errno
import os
import sys
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import FileAssetStatus, ProcessingOperationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services import processing_operation_executor
from backend.app.services.processing_operation_admission import admit_pdf_extraction
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from pypdf import PdfWriter
from sqlalchemy import delete, func, select, update
from tests.integration.stored_files import store_file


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
    asset_metadata: tuple[object, ...]
    content: bytes


def build_pdf_with_marker(marker: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue() + f"\n% {marker}\n".encode()


_WORKER_RESTART_CHILD_SCRIPT = """
import asyncio
import os
from pathlib import Path

from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.services import processing_operation_executor
from backend.app.services.processing_operation_worker import ProcessingOperationWorker


async def block_pdf_extraction(*args: object, **kwargs: object) -> None:
    Path(os.environ["FORGESTRUCT_WORKER_TEST_STARTED_FILE"]).touch()
    await asyncio.Event().wait()


async def main() -> None:
    if os.environ["FORGESTRUCT_WORKER_TEST_BLOCK"] == "1":
        processing_operation_executor.extract_file_asset_pdf = block_pdf_extraction

    settings = get_settings().model_copy(
        update={"storage_local_path": os.environ["FORGESTRUCT_WORKER_TEST_STORAGE_ROOT"]}
    )
    worker = ProcessingOperationWorker(
        AsyncSessionFactory,
        settings,
        worker_id=os.environ["FORGESTRUCT_WORKER_TEST_ID"],
    )
    result = await worker.run_once()
    if os.environ["FORGESTRUCT_WORKER_TEST_BLOCK"] == "0":
        if result is None or result.outcome.value != "completed":
            raise RuntimeError("restarted worker did not complete the expired operation")


asyncio.run(main())
"""


def processing_settings(storage_root: Path) -> Settings:
    return get_settings().model_copy(
        update={
            "storage_local_path": str(storage_root),
            "processing_worker_max_attempts": 2,
            "processing_retry_initial_delay_seconds": 30,
            "processing_retry_jitter_ratio": 0.0,
        }
    )


def asset_metadata(asset: FileAsset) -> tuple[object, ...]:
    return (
        asset.id,
        asset.project_id,
        asset.ingestion_batch_id,
        asset.registration_operation_id,
        asset.original_filename,
        asset.original_extension,
        asset.declared_media_type,
        asset.size_bytes,
        asset.sha256,
        asset.storage_backend,
        asset.storage_key,
        asset.status,
        asset.created_at,
        asset.updated_at,
    )


async def create_stored_pdf_operation(
    content: bytes,
    *,
    storage_root: Path,
    staging_root: Path,
    filename: str = "worker-failure.pdf",
) -> StoredPdfOperation:
    staged_path = staging_root / f"{uuid4()}.pdf"
    staged_path.parent.mkdir(parents=True, exist_ok=True)
    staged_path.write_bytes(content)
    workspace = Workspace(name=f"Worker Failure Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Worker Failure Project {uuid4()}",
    )
    storage = LocalStorageBackend(storage_root)
    async with AsyncSessionFactory() as session:
        session.add(project)
        await session.flush()
        workspace_id = workspace.id
        project_id = project.id
        await session.commit()

        asset = await store_file(
            session,
            storage,
            staged_path,
            project_id=project_id,
            original_filename=filename,
            declared_media_type="application/pdf",
        )
        asset_id = asset.id
        storage_key = asset.storage_key

    async with AsyncSessionFactory() as session:
        operation = await admit_pdf_extraction(session, asset_id)
        operation_id = operation.id

    async with AsyncSessionFactory() as session:
        persisted_asset = await session.get(FileAsset, asset_id)
        assert persisted_asset is not None
        metadata = asset_metadata(persisted_asset)

    return StoredPdfOperation(
        workspace_id=workspace_id,
        project_id=project_id,
        asset_id=asset_id,
        operation_id=operation_id,
        storage_key=storage_key,
        asset_metadata=metadata,
        content=content,
    )


async def read_persisted_state(
    fixture: StoredPdfOperation,
    *,
    storage_root: Path,
) -> tuple[ProcessingOperation, tuple[object, ...], datetime]:
    async with AsyncSessionFactory() as session:
        operation = await session.get(ProcessingOperation, fixture.operation_id)
        asset = await session.get(FileAsset, fixture.asset_id)
        database_now = await session.scalar(select(func.clock_timestamp()))

    assert operation is not None
    assert asset is not None
    assert database_now is not None
    assert asset_metadata(asset) == fixture.asset_metadata
    assert (storage_root / fixture.storage_key).read_bytes() == fixture.content
    assert asset.status == FileAssetStatus.AVAILABLE
    return operation, asset_metadata(asset), database_now


async def cleanup_stored_pdf_operation(fixture: StoredPdfOperation) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        registration_operation_ids = select(FileRegistrationOperation.id).where(
            FileRegistrationOperation.project_id == fixture.project_id
        )
        await session.execute(
            delete(ProcessingOperation).where(ProcessingOperation.id == fixture.operation_id)
        )
        await session.execute(
            delete(StorageWriteIntent).where(StorageWriteIntent.file_asset_id == fixture.asset_id)
        )
        await session.execute(
            delete(StorageWriteIntent).where(
                StorageWriteIntent.registration_operation_id.in_(registration_operation_ids)
            )
        )
        await session.execute(delete(FileAsset).where(FileAsset.id == fixture.asset_id))
        await session.execute(
            delete(FileRegistrationOperation).where(
                FileRegistrationOperation.project_id == fixture.project_id
            )
        )
        await session.execute(delete(Project).where(Project.id == fixture.project_id))
        await session.execute(delete(Workspace).where(Workspace.id == fixture.workspace_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_retries_transient_extraction_failure_to_configured_limit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    document_marker = "private-document-content-marker"
    sensitive_detail = "sensitive-upstream-secret"
    content = build_pdf_with_marker(document_marker)
    fixture = await create_stored_pdf_operation(
        content,
        storage_root=storage_root,
        staging_root=staging_root,
    )
    extraction_calls = 0

    async def fail_transiently(*args: object, **kwargs: object) -> None:
        nonlocal extraction_calls
        extraction_calls += 1
        raise RuntimeError(f"{sensitive_detail}; document={document_marker}")

    monkeypatch.setattr(
        processing_operation_executor,
        "extract_file_asset_pdf",
        fail_transiently,
    )
    worker = ProcessingOperationWorker(
        AsyncSessionFactory,
        processing_settings(storage_root),
        worker_id="worker-failure-retry-test",
    )

    try:
        first_result = await worker.run_once()
        assert first_result is not None
        assert first_result.outcome == ProcessingExecutionOutcome.RETRY_WAIT

        first_operation, _, first_database_now = await read_persisted_state(
            fixture,
            storage_root=storage_root,
        )
        assert first_operation.status == ProcessingOperationStatus.RETRY_WAIT
        assert first_operation.attempt_count == 1
        assert first_operation.next_attempt_at is not None
        assert first_operation.next_attempt_at > first_database_now
        assert first_operation.lease_owner is None
        assert first_operation.lease_expires_at is None
        assert first_operation.last_error_code == "PDF_EXTRACTION_FAILED"
        assert first_operation.last_error == "PDF extraction processing failed."
        assert sensitive_detail not in first_operation.last_error
        assert document_marker not in first_operation.last_error
        assert extraction_calls == 1

        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == fixture.operation_id)
                .values(next_attempt_at=func.clock_timestamp())
            )

        second_result = await worker.run_once()
        assert second_result is not None
        assert second_result.outcome == ProcessingExecutionOutcome.NEEDS_ATTENTION

        second_operation, _, _ = await read_persisted_state(
            fixture,
            storage_root=storage_root,
        )
        assert second_operation.status == ProcessingOperationStatus.NEEDS_ATTENTION
        assert second_operation.attempt_count == 2
        assert second_operation.next_attempt_at is None
        assert second_operation.lease_owner is None
        assert second_operation.lease_expires_at is None
        assert second_operation.last_error_code == "PDF_EXTRACTION_FAILED"
        assert second_operation.last_error == "PDF extraction processing failed."
        assert extraction_calls == 2

        third_result = await worker.run_once()
        assert third_result is None
        assert extraction_calls == 2

        final_operation, _, _ = await read_persisted_state(
            fixture,
            storage_root=storage_root,
        )
        assert final_operation.status == ProcessingOperationStatus.NEEDS_ATTENTION
        assert final_operation.attempt_count == 2
    finally:
        await cleanup_stored_pdf_operation(fixture)


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_retries_after_a_full_disk_and_completes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    fixture = await create_stored_pdf_operation(
        build_pdf_with_marker("full disk"),
        storage_root=storage_root,
        staging_root=tmp_path / "staging",
    )
    worker = ProcessingOperationWorker(
        AsyncSessionFactory,
        processing_settings(storage_root),
        worker_id="worker-full-disk-test",
    )

    async def fill_disk(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    try:
        with monkeypatch.context() as full_disk:
            full_disk.setattr(LocalStorageBackend, "copy_to", fill_disk)
            first_result = await worker.run_once()
        assert first_result is not None
        assert first_result.outcome == ProcessingExecutionOutcome.RETRY_WAIT
        async with AsyncSessionFactory() as session, session.begin():
            operation = await session.get_one(ProcessingOperation, fixture.operation_id)
            assert operation.last_error_code == "STORAGE_CAPACITY_UNAVAILABLE"
            operation.next_attempt_at = func.clock_timestamp()

        second_result = await worker.run_once()
        assert second_result is not None
        assert second_result.outcome == ProcessingExecutionOutcome.COMPLETED
    finally:
        await cleanup_stored_pdf_operation(fixture)


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_persists_permanent_malformed_pdf_failure(
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    document_marker = "private-malformed-pdf-content"
    content = f"%PDF-1.7\n% {document_marker}\nnot a valid PDF object graph\n".encode()
    fixture = await create_stored_pdf_operation(
        content,
        storage_root=storage_root,
        staging_root=staging_root,
        filename="malformed-worker-failure.pdf",
    )
    worker = ProcessingOperationWorker(
        AsyncSessionFactory,
        processing_settings(storage_root),
        worker_id="worker-failure-parser-test",
    )

    try:
        result = await worker.run_once()
        assert result is not None
        assert result.outcome == ProcessingExecutionOutcome.FAILED

        operation, _, _ = await read_persisted_state(
            fixture,
            storage_root=storage_root,
        )
        assert operation.status == ProcessingOperationStatus.FAILED
        assert operation.attempt_count == 1
        assert operation.next_attempt_at is None
        assert operation.lease_owner is None
        assert operation.lease_expires_at is None
        assert operation.last_error_code == "PDF_INVALID"
        assert operation.last_error == "The PDF could not be parsed as a valid document."
        assert document_marker not in operation.last_error
    finally:
        await cleanup_stored_pdf_operation(fixture)


@pytest.mark.asyncio(loop_scope="module")
async def test_worker_process_restart_reclaims_expired_lease(tmp_path: Path) -> None:
    storage_root = tmp_path / "permanent-storage"
    staging_root = tmp_path / "staging"
    fixture = await create_stored_pdf_operation(
        build_pdf_with_marker("worker-restart-recovery"),
        storage_root=storage_root,
        staging_root=staging_root,
        filename="worker-restart.pdf",
    )
    started_file = tmp_path / "worker-started"
    repo_root = Path(__file__).resolve().parents[2]
    first_worker_id = f"worker-restart-killed-{uuid4()}"
    second_worker_id = f"worker-restart-recovered-{uuid4()}"
    worker_environment = os.environ.copy()
    worker_environment.update(
        {
            "FORGESTRUCT_WORKER_TEST_STARTED_FILE": str(started_file),
            "FORGESTRUCT_WORKER_TEST_STORAGE_ROOT": str(storage_root),
            "PROCESSING_WORKER_LEASE_SECONDS": "5",
            "PROCESSING_WORKER_LEASE_RENEWAL_SECONDS": "4",
        }
    )
    first_worker: asyncio.subprocess.Process | None = None
    restarted_worker: asyncio.subprocess.Process | None = None

    try:
        first_environment = worker_environment | {
            "FORGESTRUCT_WORKER_TEST_BLOCK": "1",
            "FORGESTRUCT_WORKER_TEST_ID": first_worker_id,
        }
        first_worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            _WORKER_RESTART_CHILD_SCRIPT,
            cwd=repo_root,
            env=first_environment,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        loop = asyncio.get_running_loop()
        start_deadline = loop.time() + 15
        while not started_file.exists() and first_worker.returncode is None:
            if loop.time() >= start_deadline:
                break
            await asyncio.sleep(0.05)

        assert started_file.exists(), (
            "worker subprocess did not enter the claimed PDF extraction; "
            f"exit code: {first_worker.returncode}"
        )
        async with AsyncSessionFactory() as session:
            claimed_operation = await session.get(ProcessingOperation, fixture.operation_id)
        assert claimed_operation is not None
        assert claimed_operation.status == ProcessingOperationStatus.PROCESSING
        assert claimed_operation.attempt_count == 1
        assert claimed_operation.lease_owner == first_worker_id
        assert claimed_operation.lease_expires_at is not None

        first_worker.kill()
        await asyncio.wait_for(first_worker.wait(), timeout=10)
        assert first_worker.returncode != 0

        lease_deadline = loop.time() + 15
        lease_expired = False
        while loop.time() < lease_deadline:
            async with AsyncSessionFactory() as session:
                operation = await session.get(ProcessingOperation, fixture.operation_id)
                database_now = await session.scalar(select(func.clock_timestamp()))
            assert operation is not None
            assert database_now is not None
            if (
                operation.lease_expires_at is not None
                and operation.lease_expires_at <= database_now
            ):
                lease_expired = True
                break
            await asyncio.sleep(0.05)
        assert lease_expired, "killed worker lease did not expire within the bounded wait"

        second_environment = worker_environment | {
            "FORGESTRUCT_WORKER_TEST_BLOCK": "0",
            "FORGESTRUCT_WORKER_TEST_ID": second_worker_id,
        }
        restarted_worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            _WORKER_RESTART_CHILD_SCRIPT,
            cwd=repo_root,
            env=second_environment,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        exit_code = await asyncio.wait_for(restarted_worker.wait(), timeout=45)
        assert exit_code == 0

        operation, _, _ = await read_persisted_state(fixture, storage_root=storage_root)
        assert operation.status == ProcessingOperationStatus.COMPLETED
        assert operation.attempt_count == 2
        assert operation.lease_owner is None
        assert operation.lease_expires_at is None
        async with AsyncSessionFactory() as session:
            extraction_count = await session.scalar(
                select(func.count())
                .select_from(PdfExtraction)
                .where(PdfExtraction.file_asset_id == fixture.asset_id)
            )
        assert extraction_count == 1
    finally:
        for worker_process in (first_worker, restarted_worker):
            if worker_process is None:
                continue
            if worker_process.returncode is None:
                worker_process.kill()
            await asyncio.wait_for(worker_process.wait(), timeout=10)
        await cleanup_stored_pdf_operation(fixture)
