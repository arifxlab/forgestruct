import os
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from types import SimpleNamespace, TracebackType
from unittest.mock import Mock
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.models.enums import FileAssetStatus
from backend.app.services import csv_asset_extraction, csv_extraction
from backend.app.services.csv_asset_extraction import extract_file_asset_csv
from backend.app.services.csv_extraction import CsvResourceLimitError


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
    def __init__(self, source: Path) -> None:
        self.source = source
        self.copy_path: Path | None = None
        self.copied_storage_key: str | None = None

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        self.copied_storage_key = storage_key
        self.copy_path = destination
        destination.write_bytes(self.source.read_bytes())


def build_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "postgres_password": "test-postgres-password",
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/1",
        "celery_result_backend": "redis://localhost:6379/2",
        "secret_key": "test-secret-key",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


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
async def test_csv_asset_extraction_uses_temporary_copy_and_preserves_original(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "stored-original.csv"
    source.write_bytes(b"first,second\n1,2\n")
    original_bytes = source.read_bytes()
    storage = CopyStorage(source)
    settings = build_settings()
    create_backend = Mock(return_value=storage)
    monkeypatch.setattr(csv_asset_extraction, "create_storage_backend_for", create_backend)

    result = await extract_file_asset_csv(
        AssetSession(available_asset(size_bytes=len(original_bytes))),  # type: ignore[arg-type]
        uuid4(),
        settings,
    )

    create_backend.assert_called_once_with("recorded-backend", settings)
    assert storage.copied_storage_key == "original-object-key"
    assert result.rows == (("first", "second"), ("1", "2"))
    assert source.read_bytes() == original_bytes
    assert storage.copy_path is not None
    assert not storage.copy_path.exists()


@pytest.mark.asyncio
async def test_csv_asset_parser_does_not_run_in_the_service_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "stored-original.csv"
    source.write_bytes(b"first,second\n1,2\n")
    storage = CopyStorage(source)
    parser_process_ids: list[int] = []
    parse_csv = csv_extraction.parse_csv

    def record_parser_process(path: Path, settings: Settings | None = None):
        parser_process_ids.append(os.getpid())
        return parse_csv(path, settings)

    monkeypatch.setattr(csv_extraction, "parse_csv", record_parser_process)
    monkeypatch.setattr(
        csv_asset_extraction,
        "parse_csv",
        record_parser_process,
        raising=False,
    )
    monkeypatch.setattr(
        csv_asset_extraction,
        "create_storage_backend_for",
        Mock(return_value=storage),
    )

    result = await extract_file_asset_csv(
        AssetSession(available_asset(size_bytes=len(source.read_bytes()))),  # type: ignore[arg-type]
        uuid4(),
        build_settings(),
    )

    assert result.rows == (("first", "second"), ("1", "2"))
    assert parser_process_ids == []


@pytest.mark.asyncio
async def test_csv_asset_extraction_enforces_actual_copied_size(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "stored-original.csv"
    source.write_bytes(b"12345")
    storage = CopyStorage(source)
    settings = build_settings(processing_csv_max_input_bytes=4)
    monkeypatch.setattr(
        csv_asset_extraction,
        "create_storage_backend_for",
        Mock(return_value=storage),
    )

    with pytest.raises(CsvResourceLimitError) as error:
        await extract_file_asset_csv(
            AssetSession(available_asset(size_bytes=1)),  # type: ignore[arg-type]
            uuid4(),
            settings,
        )

    assert error.value.error_code == "CSV_INPUT_LIMIT_EXCEEDED"
    assert storage.copy_path is not None
    assert not storage.copy_path.exists()
