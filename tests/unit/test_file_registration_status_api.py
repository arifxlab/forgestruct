from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.app.core.authorization import require_project_reader
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileRegistrationStatus, MalwareScanStatus
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client() -> AsyncGenerator[tuple[TestClient, AsyncMock], None]:
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[require_project_reader] = lambda: None

    try:
        with TestClient(app) as test_client:
            yield test_client, session
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_project_reader, None)


def test_file_registration_status_returns_operation_for_project(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    project_id = uuid4()
    operation_id = uuid4()
    created_at = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
    updated_at = datetime(2025, 1, 3, 4, 5, 6, tzinfo=UTC)
    operation = SimpleNamespace(
        id=operation_id,
        project_id=project_id,
        ingestion_batch_id=None,
        status=FileRegistrationStatus.PENDING,
        original_filename="report.txt",
        size_bytes=7,
        sha256="a" * 64,
        attempt_count=2,
        recovery_count=0,
        last_recovered_at=None,
        next_attempt_at=None,
        last_error_code="temporary_failure",
        last_error="A temporary failure.",
        relative_path="docs/report.txt",
        detected_format="txt",
        detected_media_type="text/plain",
        file_category="text",
        extension_mismatch=False,
        scan_status=MalwareScanStatus.CLEAN,
        scan_engine="ClamAV 1.5.5/1/date",
        scan_signature=None,
        scanned_at=created_at,
        created_at=created_at,
        updated_at=updated_at,
    )
    session.scalar.return_value = operation
    asset_id = uuid4()
    session.execute.return_value = [(operation_id, asset_id)]

    response = test_client.get(f"/projects/{project_id}/file-registrations/{operation_id}")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(operation_id),
        "project_id": str(project_id),
        "ingestion_batch_id": None,
        "status": FileRegistrationStatus.PENDING.value,
        "original_filename": "report.txt",
        "size_bytes": 7,
        "sha256": "a" * 64,
        "attempt_count": 2,
        "recovery_count": 0,
        "last_recovered_at": None,
        "next_attempt_at": None,
        "last_error_code": "temporary_failure",
        "last_error": "A temporary failure.",
        "file_asset_id": str(asset_id),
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

    statement = session.scalar.await_args.args[0]
    where_clause = statement.whereclause
    assert where_clause is not None
    params = {clause.left.key: clause.right.value for clause in where_clause.clauses}
    assert params == {"id": operation_id, "project_id": project_id}


def test_file_registration_status_returns_not_found_when_operation_is_not_in_project(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    project_id = uuid4()
    operation_id = uuid4()
    session.scalar.return_value = None

    response = test_client.get(f"/projects/{project_id}/file-registrations/{operation_id}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_found"

    statement = session.scalar.await_args.args[0]
    where_clause = statement.whereclause
    assert where_clause is not None
    params = {clause.left.key: clause.right.value for clause in where_clause.clauses}
    assert project_id in params.values()
    assert operation_id in params.values()
