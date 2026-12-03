from pathlib import Path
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
from backend.app.storage.factory import UnsupportedStorageBackendError
from backend.app.storage.local import LocalStorageBackend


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

    async def extract_temporary_pdf(path: Path) -> PdfExtractionResult:
        assert path.is_file()
        assert path.read_bytes() == b"stored PDF contents"
        extracted_paths.append(path)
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
    extract_pdf_mock.assert_awaited_once()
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
