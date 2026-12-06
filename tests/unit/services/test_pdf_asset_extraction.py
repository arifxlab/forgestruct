import asyncio
import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import backend.app.models.pdf_extraction  # noqa: F401
import pytest
from backend.app.core.config import Settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace as _Workspace
from backend.app.services import pdf_asset_extraction
from backend.app.services import pdf_extraction as pdf_extraction_service
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
    extract_file_asset_pdf,
)
from backend.app.services.pdf_extraction import (
    PdfExtractionResult,
    PdfMetadata,
    PdfPageText,
)
from backend.app.storage import local as local_storage
from backend.app.storage.factory import UnsupportedStorageBackendError
from backend.app.storage.local import LocalStorageBackend
from pypdf import PdfWriter


def build_settings(storage_path: Path) -> Settings:
    """Create isolated settings without loading the local .env file."""
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        storage_backend="local",
        storage_local_path=str(storage_path),
    )


def build_asset(
    *,
    status: FileAssetStatus = FileAssetStatus.AVAILABLE,
    storage_backend: str = "local",
    registration_operation: FileRegistrationOperation | None = None,
) -> FileAsset:
    """Build a file asset for service tests."""
    project_id = uuid4()
    project = Project(
        id=project_id,
        name="Test project",
        workspace=_Workspace(name="Test workspace"),
    )
    return FileAsset(
        id=uuid4(),
        project_id=project_id,
        project=project,
        original_filename="document.pdf",
        size_bytes=1,
        sha256="0" * 64,
        storage_backend=storage_backend,
        storage_key=str(uuid4()),
        status=status,
        registration_operation=registration_operation,
    )


def build_extraction_result() -> PdfExtractionResult:
    return PdfExtractionResult(
        metadata=PdfMetadata(
            title="Test document",
            author=None,
            subject=None,
            creator=None,
            producer=None,
        ),
        page_count=1,
        pages=(PdfPageText(page_number=1, text="test content"),),
    )


def build_session() -> AsyncMock:
    session = AsyncMock()
    session.begin = Mock(return_value=AsyncMock())
    return session


@pytest.mark.asyncio
async def test_extract_file_asset_pdf_copies_to_temporary_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_asset()
    settings = build_settings(tmp_path / "permanent-storage")
    storage = LocalStorageBackend(root=settings.storage_local_path)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"stored PDF contents")
    await storage.store(source, asset.storage_key)

    expected_result = build_extraction_result()
    extracted_paths: list[Path] = []
    input_directories = []

    async def extract_temporary_pdf(
        path: Path,
        _settings: Settings,
        *,
        input_directory: object,
    ) -> PdfExtractionResult:
        assert path.is_file()
        assert path.read_bytes() == b"stored PDF contents"
        extracted_paths.append(path)
        input_directories.append(input_directory)
        return expected_result

    extract_pdf_mock = AsyncMock(side_effect=extract_temporary_pdf)
    monkeypatch.setattr(pdf_asset_extraction, "extract_pdf", extract_pdf_mock)
    session = build_session()
    session.scalar.return_value = asset

    result = await extract_file_asset_pdf(session, asset.id, settings)

    assert result is expected_result
    assert len(extracted_paths) == 1
    assert not extracted_paths[0].exists()
    assert extracted_paths[0] != storage._get_object_path(asset.storage_key)
    assert len(input_directories) == 1
    assert not extracted_paths[0].parent.exists()
    extract_pdf_mock.assert_awaited_once_with(
        extracted_paths[0],
        settings,
        input_directory=input_directories[0],
    )
    session.scalar.assert_awaited_once()
    session.begin.assert_called_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_extract_file_asset_pdf_cleans_up_after_extraction_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_asset()
    settings = build_settings(tmp_path / "permanent-storage")
    storage = LocalStorageBackend(root=settings.storage_local_path)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"stored PDF contents")
    await storage.store(source, asset.storage_key)

    extract_pdf_mock = AsyncMock(side_effect=RuntimeError("extraction failed"))
    monkeypatch.setattr(pdf_asset_extraction, "extract_pdf", extract_pdf_mock)
    session = build_session()
    session.scalar.return_value = asset

    with pytest.raises(RuntimeError, match="extraction failed"):
        await extract_file_asset_pdf(session, asset.id, settings)

    temporary_pdf = extract_pdf_mock.await_args.args[0]
    assert not temporary_pdf.exists()


@pytest.mark.asyncio
async def test_cancelled_asset_copy_keeps_input_directory_until_local_copy_stops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_asset()
    settings = build_settings(tmp_path / "permanent-storage")
    storage = LocalStorageBackend(root=settings.storage_local_path)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"stored PDF contents")
    await storage.store(source, asset.storage_key)

    copy_started = threading.Event()
    release_copy = threading.Event()
    copy_finished = threading.Event()
    copy_operation_stopped = threading.Event()
    copied_directory: list[Path] = []
    cleanup_calls: list[bool] = []
    real_copyfileobj = local_storage.shutil.copyfileobj
    real_copy_to_sync = LocalStorageBackend._copy_to_sync
    real_input_cleanup = pdf_extraction_service.PdfInputDirectory._cleanup_temporary_directory

    def track_copy_destination(
        backend: LocalStorageBackend,
        storage_key: str,
        destination: Path,
    ) -> None:
        copied_directory.append(destination.parent)
        try:
            real_copy_to_sync(backend, storage_key, destination)
        finally:
            copy_operation_stopped.set()

    def track_input_cleanup(input_directory: pdf_extraction_service.PdfInputDirectory) -> None:
        cleanup_calls.append(copy_operation_stopped.is_set())
        real_input_cleanup(input_directory)

    def blocked_copyfileobj(source_file: Any, destination_file: Any, *args: Any) -> None:
        copy_started.set()
        try:
            if not release_copy.wait(3.0):
                raise TimeoutError("test copy release was not signalled")
            real_copyfileobj(source_file, destination_file, *args)
        finally:
            copy_finished.set()

    monkeypatch.setattr(LocalStorageBackend, "_copy_to_sync", track_copy_destination)
    monkeypatch.setattr(local_storage.shutil, "copyfileobj", blocked_copyfileobj)
    monkeypatch.setattr(
        pdf_extraction_service.PdfInputDirectory,
        "_cleanup_temporary_directory",
        track_input_cleanup,
    )
    extract_pdf_mock = AsyncMock()
    monkeypatch.setattr(pdf_asset_extraction, "extract_pdf", extract_pdf_mock)
    session = build_session()
    session.scalar.return_value = asset
    extraction = asyncio.create_task(extract_file_asset_pdf(session, asset.id, settings))

    try:
        assert await asyncio.to_thread(copy_started.wait, 1.0), (
            f"copy task done={extraction.done()}, "
            f"exception={extraction.exception() if extraction.done() else None}"
        )
        input_directory = copied_directory[0]
        copied_temporary_file = next(input_directory.glob(".forgestruct-copy-*.tmp"))
        extraction.cancel()
        await asyncio.sleep(0)

        assert not extraction.done()
        assert input_directory.is_dir()
        assert copied_temporary_file.is_file()
        assert not (input_directory / "asset.pdf").exists()
        assert cleanup_calls == []
        extract_pdf_mock.assert_not_awaited()

        release_copy.set()
        with pytest.raises(asyncio.CancelledError):
            await extraction

        assert copy_finished.is_set()
        assert not input_directory.exists()
        assert cleanup_calls == [True]
        extract_pdf_mock.assert_not_awaited()
    finally:
        release_copy.set()
        await asyncio.gather(extraction, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_asset_extraction_retains_real_input_until_parser_completes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_asset()
    settings = build_settings(tmp_path / "permanent-storage")
    storage = LocalStorageBackend(root=settings.storage_local_path)
    source = tmp_path / "source.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(source)
    await storage.store(source, asset.storage_key)

    monkeypatch.setattr(pdf_extraction_service, "_PARSER_CANCELLATION_WAIT_SECONDS", 0.0)
    parser_started = threading.Event()
    release_parser = threading.Event()
    actual_parser = pdf_extraction_service._run_pdf_process
    parser_input_paths: list[Path] = []

    def blocked_parser(path: Path, **kwargs: Any) -> PdfExtractionResult:
        parser_input_paths.append(path)
        parser_started.set()
        if not release_parser.wait(3.0):
            raise TimeoutError("test parser release was not signalled")
        return actual_parser(path, **kwargs)

    monkeypatch.setattr(pdf_extraction_service, "_run_pdf_process", blocked_parser)
    session = build_session()
    session.scalar.return_value = asset
    extraction = asyncio.create_task(extract_file_asset_pdf(session, asset.id, settings))

    try:
        assert await asyncio.to_thread(parser_started.wait, 1.0)
        parser_input = parser_input_paths[0]
        input_directory = parser_input.parent
        assert parser_input.is_file()
        assert pdf_extraction_service._PARSER_EXECUTIONS.active_count() == 1

        extraction.cancel()
        with pytest.raises(asyncio.CancelledError):
            await extraction

        assert input_directory.is_dir()
        assert parser_input.is_file()
        assert pdf_extraction_service._PARSER_EXECUTIONS.active_count() == 1

        release_parser.set()
        assert await pdf_extraction_service.drain_pdf_parser_executions(3.0) == 0
        assert not input_directory.exists()
        assert pdf_extraction_service._PARSER_EXECUTIONS.active_count() == 0
    finally:
        release_parser.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction_service.drain_pdf_parser_executions(3.0)


@pytest.mark.asyncio
async def test_extract_file_asset_pdf_rejects_missing_asset() -> None:
    session = build_session()
    session.scalar.return_value = None

    with pytest.raises(FileAssetNotFoundError):
        await extract_file_asset_pdf(session, uuid4())


@pytest.mark.asyncio
async def test_extract_file_asset_pdf_rejects_unavailable_asset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = build_asset(status=FileAssetStatus.REGISTERED)
    session = build_session()
    session.scalar.return_value = asset
    storage_factory = AsyncMock()
    monkeypatch.setattr(
        pdf_asset_extraction,
        "create_storage_backend_for",
        storage_factory,
    )

    with pytest.raises(FileAssetNotAvailableError):
        await extract_file_asset_pdf(session, asset.id, build_settings(tmp_path / "storage"))

    storage_factory.assert_not_called()


@pytest.mark.asyncio
async def test_extract_file_asset_pdf_rejects_unimplemented_asset_backend(
    tmp_path: Path,
) -> None:
    asset = build_asset(storage_backend="s3")
    session = build_session()
    session.scalar.return_value = asset

    with pytest.raises(UnsupportedStorageBackendError, match="s3.*not implemented"):
        await extract_file_asset_pdf(session, asset.id, build_settings(tmp_path / "storage"))
