import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.core.authorization import (
    require_file_asset_reader,
    require_file_asset_writer,
    require_processing_operation_reader,
)
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus, ProcessingOperationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.txt_extraction import TxtExtraction
from backend.app.models.workspace import Workspace
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def create_worker_session_factory(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


async def create_text_asset(
    session: AsyncSession,
    storage: LocalStorageBackend,
    tmp_path: Path,
    content: bytes,
    filename: str,
) -> FileAsset:
    workspace = Workspace(name=f"TXT Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"TXT Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename=filename,
        original_extension=Path(filename).suffix,
        declared_media_type="text/plain",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    session.add(asset)
    await session.flush()
    source = tmp_path / filename
    source.write_bytes(content)
    await storage.store(source, asset.storage_key)
    await session.commit()
    return asset


def override_api_dependencies(
    session_factory: async_sessionmaker[AsyncSession],
    settings,
) -> None:
    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[require_processing_operation_reader] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings


def clear_api_dependency_overrides() -> None:
    for dependency in (
        get_db_session,
        require_file_asset_reader,
        require_file_asset_writer,
        require_processing_operation_reader,
        get_settings,
    ):
        app.dependency_overrides.pop(dependency, None)


@pytest.mark.asyncio
async def test_txt_api_worker_persistence_provenance_and_pagination_lifecycle(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    session_factory = create_worker_session_factory(db_session)
    content = b"Alpha\r\n\r\nOmega\n"
    asset = await create_text_asset(db_session, storage, tmp_path, content, "notes.txt")
    original_copy = tmp_path / "original-copy.txt"
    await storage.copy_to(asset.storage_key, original_copy)
    override_api_dependencies(session_factory, settings)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            admitted = await client.post(f"/files/{asset.id}/txt-extraction")
            assert admitted.status_code == 202
            operation_id = admitted.json()["id"]
            assert admitted.json()["operation_type"] == "txt_extraction"

            duplicate = await client.post(f"/files/{asset.id}/txt-extraction")
            assert duplicate.status_code == 409

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"txt-lifecycle-worker-{uuid4()}",
            )
            worker_result = await worker.run_once()
            assert worker_result is not None
            assert worker_result.operation_id == UUID(operation_id)
            assert worker_result.outcome == ProcessingExecutionOutcome.COMPLETED

            status_response = await client.get(f"/processing-operations/{operation_id}")
            assert status_response.status_code == 200
            assert status_response.json()["status"] == "completed"

            first_page = await client.get(
                f"/files/{asset.id}/txt-extraction?limit=2",
            )
            second_page = await client.get(
                f"/files/{asset.id}/txt-extraction?limit=2&after_sequence=2",
            )
            assert first_page.status_code == second_page.status_code == 200
            first_result = first_page.json()
            assert first_result["items"] == [
                {"sequence_number": 1, "text": "Alpha"},
                {"sequence_number": 2, "text": ""},
            ]
            assert first_result["next_after_sequence"] == 2
            assert first_result["line_count"] == 3
            assert first_result["character_count"] == len("Alpha\r\n\r\nOmega\n")
            assert first_result["file_asset_id"] == str(asset.id)
            assert first_result["processing_operation_id"] == operation_id
            assert first_result["source_sha256"] == hashlib.sha256(content).hexdigest()
            assert first_result["extractor_version"] == "1.0"
            assert first_result["created_at"]
            assert second_page.json()["items"] == [{"sequence_number": 3, "text": "Omega"}]
            assert second_page.json()["next_after_sequence"] is None

        after_copy = tmp_path / "after-copy.txt"
        await storage.copy_to(asset.storage_key, after_copy)
        assert after_copy.read_bytes() == original_copy.read_bytes() == content

        async with session_factory() as session:
            extraction = await session.scalar(
                select(TxtExtraction).where(TxtExtraction.file_asset_id == asset.id)
            )
            operation = await session.get(ProcessingOperation, UUID(operation_id))
        assert extraction is not None
        assert extraction.source_sha256 == hashlib.sha256(content).hexdigest()
        assert extraction.processing_operation_id == UUID(operation_id)
        assert extraction.extractor_version == "1.0"
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.COMPLETED
    finally:
        clear_api_dependency_overrides()


@pytest.mark.asyncio
async def test_malformed_txt_fails_permanently_without_persisting_result(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    session_factory = create_worker_session_factory(db_session)
    asset = await create_text_asset(
        db_session,
        storage,
        tmp_path,
        b"\xff\xfe\x00\xd8",
        "malformed.txt",
    )
    override_api_dependencies(session_factory, settings)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            admitted = await client.post(f"/files/{asset.id}/txt-extraction")
            assert admitted.status_code == 202
            operation_id = UUID(admitted.json()["id"])

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"txt-invalid-worker-{uuid4()}",
            )
            result = await worker.run_once()
            assert result is not None
            assert result.operation_id == operation_id

            operation_response = await client.get(f"/processing-operations/{operation_id}")
            extraction_response = await client.get(f"/files/{asset.id}/txt-extraction")
            assert operation_response.status_code == 200
            assert operation_response.json()["status"] == "failed"
            assert operation_response.json()["last_error_code"] == "TXT_UNSUPPORTED_ENCODING"
            assert extraction_response.status_code == 409

        async with session_factory() as session:
            extraction = await session.scalar(
                select(TxtExtraction).where(TxtExtraction.file_asset_id == asset.id)
            )
            operation = await session.get(ProcessingOperation, operation_id)
        assert extraction is None
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.FAILED
    finally:
        clear_api_dependency_overrides()


@pytest.mark.asyncio
async def test_corrupted_storage_fails_integrity_check_without_persisting_result(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    session_factory = create_worker_session_factory(db_session)
    original_content = b"registered source content"
    asset = await create_text_asset(
        db_session,
        storage,
        tmp_path,
        original_content,
        "tampered.txt",
    )
    await storage.delete(asset.storage_key)
    corrupt_source = tmp_path / "tampered-copy.txt"
    corrupt_source.write_bytes(b"corrupt data with a different size")
    await storage.store(corrupt_source, asset.storage_key)
    override_api_dependencies(session_factory, settings)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            admitted = await client.post(f"/files/{asset.id}/txt-extraction")
            assert admitted.status_code == 202
            operation_id = UUID(admitted.json()["id"])

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"txt-corruption-worker-{uuid4()}",
            )
            result = await worker.run_once()
            assert result is not None
            assert result.operation_id == operation_id

            operation_response = await client.get(f"/processing-operations/{operation_id}")
            assert operation_response.status_code == 200
            assert operation_response.json()["status"] == "needs_attention"
            assert operation_response.json()["last_error_code"] == "TXT_ASSET_INTEGRITY_ERROR"
            assert "last_error" not in operation_response.json()

        async with session_factory() as session:
            extraction = await session.scalar(
                select(TxtExtraction).where(TxtExtraction.file_asset_id == asset.id)
            )
            operation = await session.get(ProcessingOperation, operation_id)
        assert extraction is None
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.NEEDS_ATTENTION
    finally:
        clear_api_dependency_overrides()
