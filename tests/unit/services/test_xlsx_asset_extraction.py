import asyncio
import hashlib
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from threading import Event
from types import SimpleNamespace, TracebackType
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.models.enums import FileAssetStatus
from backend.app.services import xlsx_asset_extraction
from backend.app.services.pdf_asset_extraction import FileAssetNotAvailableError
from backend.app.services.xlsx_asset_extraction import extract_file_asset_xlsx
from backend.app.services.xlsx_extraction import XlsxResourceLimitError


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
        destination.write_bytes(self.original_path.read_bytes())


class BlockingCopyStorage(CopyStorage):
    def __init__(self, original_path: Path, started: Event, release: Event) -> None:
        super().__init__(original_path)
        self.started = started
        self.release = release

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        self.copied_storage_key = storage_key
        self.copy_path = destination
        destination.write_bytes(b"partial-copy")
        self.started.set()
        while not self.release.is_set():
            await asyncio.sleep(0.005)
        destination.write_bytes(self.original_path.read_bytes())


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


def available_asset(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "status": FileAssetStatus.AVAILABLE,
        "storage_backend": "recorded-backend",
        "storage_key": "original-object-key",
        "size_bytes": 13,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_asset_extraction_resolves_recorded_backend_and_preserves_original(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_path = tmp_path / "stored-original.xlsx"
    original_path.write_bytes(b"immutable xlsx")
    original_digest = hashlib.sha256(original_path.read_bytes()).digest()
    storage = CopyStorage(original_path)
    settings = build_settings()
    create_backend = Mock(return_value=storage)
    monkeypatch.setattr(xlsx_asset_extraction, "create_storage_backend_for", create_backend)
    expected_result = object()
    extract = AsyncMock(return_value=expected_result)
    monkeypatch.setattr(xlsx_asset_extraction, "extract_xlsx", extract)

    result = await extract_file_asset_xlsx(
        AssetSession(available_asset()),  # type: ignore[arg-type]
        uuid4(),
        settings,
    )

    create_backend.assert_called_once_with("recorded-backend", settings)
    assert storage.copied_storage_key == "original-object-key"
    assert result is expected_result
    extract.assert_called_once()
    assert hashlib.sha256(original_path.read_bytes()).digest() == original_digest
    assert storage.copy_path is not None
    assert not storage.copy_path.exists()


@pytest.mark.asyncio
async def test_cancel_during_storage_copy_waits_for_copy_before_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_path = tmp_path / "stored-original.xlsx"
    original_path.write_bytes(b"immutable xlsx")
    original_digest = hashlib.sha256(original_path.read_bytes()).digest()
    started = Event()
    release = Event()
    storage = BlockingCopyStorage(original_path, started, release)
    monkeypatch.setattr(
        xlsx_asset_extraction,
        "create_storage_backend_for",
        Mock(return_value=storage),
    )

    task = asyncio.create_task(
        extract_file_asset_xlsx(
            AssetSession(available_asset()),  # type: ignore[arg-type]
            uuid4(),
            build_settings(),
        )
    )
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0.02)
        assert not task.done()
        assert storage.copy_path is not None
        assert storage.copy_path.exists()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert storage.copy_path is not None
    assert not storage.copy_path.exists()
    assert hashlib.sha256(original_path.read_bytes()).digest() == original_digest


@pytest.mark.asyncio
async def test_asset_extraction_rejects_unavailable_or_oversized_assets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unavailable = available_asset(status=FileAssetStatus.REGISTERED)
    with pytest.raises(FileAssetNotAvailableError):
        await extract_file_asset_xlsx(
            AssetSession(unavailable),  # type: ignore[arg-type]
            uuid4(),
            build_settings(),
        )

    storage_factory = Mock()
    monkeypatch.setattr(
        xlsx_asset_extraction,
        "create_storage_backend_for",
        storage_factory,
    )
    oversized = available_asset(size_bytes=build_settings().processing_xlsx_max_input_bytes + 1)
    with pytest.raises(XlsxResourceLimitError):
        await extract_file_asset_xlsx(
            AssetSession(oversized),  # type: ignore[arg-type]
            uuid4(),
            build_settings(),
        )
    storage_factory.assert_not_called()
