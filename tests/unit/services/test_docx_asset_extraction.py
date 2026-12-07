import hashlib
import shutil
from contextlib import AbstractAsyncContextManager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace, TracebackType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.models.enums import FileAssetStatus
from backend.app.services import docx_asset_extraction
from backend.app.services.docx_asset_extraction import extract_file_asset_docx
from backend.app.services.pdf_asset_extraction import FileAssetNotAvailableError
from docx import Document


class SessionTransaction(AbstractAsyncContextManager[None]):
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> bool:
        return False


class AssetSession:
    def __init__(self, asset: SimpleNamespace) -> None:
        self.asset = asset

    def begin(self) -> SessionTransaction:
        return SessionTransaction()

    async def scalar(self, _statement: object) -> SimpleNamespace:
        return self.asset


class CopyStorage:
    def __init__(self, original_path: Path) -> None:
        self.original_path = original_path
        self.copied_storage_key: str | None = None
        self.copy_path: Path | None = None

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        self.copied_storage_key = storage_key
        self.copy_path = destination
        shutil.copyfile(self.original_path, destination)


def build_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
    )


def build_docx() -> bytes:
    document = Document()
    document.core_properties.title = "Immutable original"
    document.add_paragraph("Stored document text")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


@pytest.mark.asyncio
async def test_asset_extraction_resolves_recorded_backend_and_preserves_original(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original = build_docx()
    original_path = tmp_path / "stored-original.docx"
    original_path.write_bytes(original)
    original_digest = hashlib.sha256(original_path.read_bytes()).digest()
    asset = SimpleNamespace(
        status=FileAssetStatus.AVAILABLE,
        storage_backend="recorded-backend",
        storage_key="original-object-key",
    )
    storage = CopyStorage(original_path)
    settings = build_settings()
    create_backend = Mock(return_value=storage)
    monkeypatch.setattr(docx_asset_extraction, "create_storage_backend_for", create_backend)

    result = await extract_file_asset_docx(
        AssetSession(asset),  # type: ignore[arg-type]
        uuid4(),
        settings,
    )

    create_backend.assert_called_once_with("recorded-backend", settings)
    assert storage.copied_storage_key == "original-object-key"
    assert result.properties.title == "Immutable original"
    assert [block.text for block in result.blocks] == ["Stored document text"]
    assert hashlib.sha256(original_path.read_bytes()).digest() == original_digest
    assert storage.copy_path is not None
    assert not storage.copy_path.exists()


@pytest.mark.asyncio
async def test_asset_extraction_rejects_unavailable_assets() -> None:
    asset = SimpleNamespace(
        status=FileAssetStatus.REGISTERED,
        storage_backend="local",
        storage_key="unavailable",
    )

    with pytest.raises(FileAssetNotAvailableError):
        await extract_file_asset_docx(
            AssetSession(asset),  # type: ignore[arg-type]
            uuid4(),
            build_settings(),
        )
