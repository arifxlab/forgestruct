import hashlib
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
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services import processing_operation_executor
from backend.app.services.file_registration import register_staged_file
from backend.app.services.file_staging import StagedFile
from backend.app.services.processing_operation_admission import admit_pdf_extraction
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from pypdf import PdfWriter
from sqlalchemy import delete, func, select, update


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
    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )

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

        asset = await register_staged_file(
            session,
            storage,
            staged_file,
            project_id=project_id,
            original_filename=filename,
            storage_backend="local",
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
