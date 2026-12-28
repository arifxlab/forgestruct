from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.app.core.authorization import require_file_asset_reader
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus, MalwareScanStatus
from backend.app.models.file_asset import FileAsset
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client() -> AsyncGenerator[tuple[TestClient, AsyncMock], None]:
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None

    try:
        with TestClient(app) as test_client:
            yield test_client, session
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)


def test_get_file_asset_returns_public_metadata(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    asset_id = uuid4()
    project_id = uuid4()
    registration_operation_id = uuid4()
    created_at = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
    updated_at = datetime(2025, 1, 3, 4, 5, 6, tzinfo=UTC)
    asset = SimpleNamespace(
        id=asset_id,
        project_id=project_id,
        ingestion_batch_id=None,
        registration_operation_id=registration_operation_id,
        original_filename="report.txt",
        original_extension=".txt",
        declared_media_type="text/plain",
        size_bytes=7,
        sha256="a" * 64,
        status=FileAssetStatus.AVAILABLE,
        created_at=created_at,
        updated_at=updated_at,
        relative_path="docs/report.txt",
        detected_format="txt",
        detected_media_type="text/plain",
        file_category="text",
        extension_mismatch=False,
        scan_status=MalwareScanStatus.CLEAN,
        scan_engine="ClamAV 1.5.5/1/date",
        scan_signature=None,
        scanned_at=created_at,
        storage_backend="local",
        storage_key="private/object/key",
    )
    session.get.return_value = asset

    response = test_client.get(f"/files/{asset_id}")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(asset_id),
        "project_id": str(project_id),
        "ingestion_batch_id": None,
        "registration_operation_id": str(registration_operation_id),
        "original_filename": "report.txt",
        "original_extension": ".txt",
        "declared_media_type": "text/plain",
        "size_bytes": 7,
        "sha256": "a" * 64,
        "status": FileAssetStatus.AVAILABLE.value,
        "relative_path": "docs/report.txt",
        "detected_format": "txt",
        "detected_media_type": "text/plain",
        "file_category": "text",
        "extension_mismatch": False,
        "scan_status": "clean",
        "scan_engine": "ClamAV 1.5.5/1/date",
        "scan_signature": None,
        "scanned_at": created_at.isoformat().replace("+00:00", "Z"),
        "created_at": created_at.isoformat().replace("+00:00", "Z"),
        "updated_at": updated_at.isoformat().replace("+00:00", "Z"),
    }
    session.get.assert_awaited_once_with(FileAsset, asset_id)


def test_get_file_asset_returns_not_found_for_unknown_id(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    asset_id = uuid4()
    session.get.return_value = None

    response = test_client.get(f"/files/{asset_id}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_found"
    session.get.assert_awaited_once_with(FileAsset, asset_id)
