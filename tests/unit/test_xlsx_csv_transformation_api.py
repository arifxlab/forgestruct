from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProjectStatus,
    WorkspaceRole,
)
from backend.app.services.xlsx_csv_transformation_admission import (
    TransformationIdempotencyConflictError,
)
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client() -> Generator[tuple[TestClient, AsyncMock], None, None]:
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    try:
        with TestClient(app) as test_client:
            yield test_client, session
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)


def build_records(
    *,
    operation_status: ProcessingOperationStatus = ProcessingOperationStatus.PENDING,
    output_asset: SimpleNamespace | None = None,
) -> tuple[
    SimpleNamespace, SimpleNamespace, SimpleNamespace, SimpleNamespace, SimpleNamespace | None
]:
    transformation_id = uuid4()
    file_asset_id = uuid4()
    project_id = uuid4()
    operation_id = uuid4()
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    transformation = SimpleNamespace(
        id=transformation_id,
        source_file_asset_id=file_asset_id,
        worksheet_id=uuid4(),
        processing_operation_id=operation_id,
        output_file_asset_id=output_asset.id if output_asset is not None else None,
        created_at=now,
        updated_at=now,
    )
    worksheet = SimpleNamespace(name="Sheet1")
    operation = SimpleNamespace(
        id=operation_id,
        file_asset_id=file_asset_id,
        status=operation_status,
        attempt_count=1,
        last_error_code=None,
    )
    source_asset = SimpleNamespace(project_id=project_id)
    return transformation, worksheet, operation, source_asset, output_asset


def result_for_records(records: object) -> SimpleNamespace:
    return SimpleNamespace(one_or_none=Mock(return_value=records))


def test_post_admits_worksheet_request_with_required_idempotency_key(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    transformation, worksheet, operation, source, output = build_records()
    admit = AsyncMock(return_value=transformation)
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.admit_xlsx_csv_transformation",
        admit,
    )
    session.execute.return_value = result_for_records(
        (transformation, worksheet, operation, source, output)
    )

    response = test_client.post(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations",
        json={"worksheet_id": str(transformation.worksheet_id)},
        headers={"Idempotency-Key": "worksheet-export-1"},
    )

    assert response.status_code == 202
    assert response.json()["id"] == str(transformation.id)
    assert response.json()["source_file_asset_id"] == str(transformation.source_file_asset_id)
    assert response.json()["worksheet_id"] == str(transformation.worksheet_id)
    assert response.json()["processing_operation_id"] == str(operation.id)
    assert response.json()["processing_operation_status"] == "pending"
    assert response.json()["output_file_asset_id"] is None
    admit.assert_awaited_once_with(
        session,
        source_file_asset_id=transformation.source_file_asset_id,
        worksheet_id=transformation.worksheet_id,
        idempotency_key="worksheet-export-1",
    )


def test_post_requires_idempotency_key(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _session = client
    admit = AsyncMock()
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.admit_xlsx_csv_transformation",
        admit,
    )

    response = test_client.post(
        f"/files/{uuid4()}/xlsx-csv-transformations",
        json={"worksheet_id": str(uuid4())},
    )

    assert response.status_code == 422
    admit.assert_not_awaited()


def test_post_maps_idempotency_conflict_to_conflict_response(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _session = client
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.admit_xlsx_csv_transformation",
        AsyncMock(side_effect=TransformationIdempotencyConflictError("private conflict detail")),
    )

    response = test_client.post(
        f"/files/{uuid4()}/xlsx-csv-transformations",
        json={"worksheet_id": str(uuid4())},
        headers={"Idempotency-Key": "same-key"},
    )

    assert response.status_code == 409
    assert "private conflict detail" not in response.text


def test_status_is_scoped_to_the_source_asset(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    transformation, *_ = build_records()
    session.execute.return_value = result_for_records(None)

    response = test_client.get(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations/{transformation.id}"
    )

    assert response.status_code == 404
    statement = session.execute.await_args.args[0]
    parameters = statement.compile().params
    assert transformation.source_file_asset_id in parameters.values()
    assert transformation.id in parameters.values()


def test_content_is_not_available_before_operation_completion(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    transformation, worksheet, operation, source, output = build_records()
    session.execute.return_value = result_for_records(
        (transformation, worksheet, operation, source, output)
    )
    create_storage = Mock()
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.create_storage_backend_for",
        create_storage,
    )

    response = test_client.get(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations/"
        f"{transformation.id}/content"
    )

    assert response.status_code == 409
    create_storage.assert_not_called()


def test_completed_content_is_downloaded_as_csv_attachment(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    output_asset = SimpleNamespace(
        id=uuid4(),
        project_id=uuid4(),
        original_filename="report-Sheet1.csv",
        original_extension=".csv",
        declared_media_type="text/csv",
        size_bytes=5,
        sha256="a" * 64,
        status=FileAssetStatus.AVAILABLE,
        created_at=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        storage_backend="local",
        storage_key=str(uuid4()),
    )
    transformation, worksheet, operation, source, _ = build_records(
        operation_status=ProcessingOperationStatus.COMPLETED,
        output_asset=output_asset,
    )
    source.project_id = output_asset.project_id
    session.execute.return_value = result_for_records(
        (transformation, worksheet, operation, source, output_asset)
    )

    async def copy_to(_storage_key: str, destination: Path) -> None:
        destination.write_bytes(b"a,b\r\n")

    storage = SimpleNamespace(copy_to=AsyncMock(side_effect=copy_to))
    create_storage = Mock(return_value=storage)
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.create_storage_backend_for",
        create_storage,
    )

    response = test_client.get(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations/"
        f"{transformation.id}/content"
    )

    assert response.status_code == 200
    assert response.content == b"a,b\r\n"
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert "report-Sheet1.csv" in response.headers["content-disposition"]
    create_storage.assert_called_once()
    storage.copy_to.assert_awaited_once()
    assert storage.copy_to.await_args.args[0] == output_asset.storage_key


def test_transformation_routes_require_authentication() -> None:
    with TestClient(app) as test_client:
        response = test_client.post(
            f"/files/{uuid4()}/xlsx-csv-transformations",
            json={"worksheet_id": str(uuid4())},
            headers={"Idempotency-Key": "required"},
        )

    assert response.status_code == 401


def test_reader_cannot_submit_transformation(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    transformation, worksheet, operation, source, output = build_records()
    session.execute.return_value = result_for_records(
        (transformation, worksheet, operation, source, output)
    )
    admit = AsyncMock()
    user = SimpleNamespace(id=uuid4())
    auth_session = AsyncMock(spec=AsyncSession)
    auth_session.execute.return_value.one_or_none = Mock(
        return_value=(
            source.project_id,
            uuid4(),
            WorkspaceRole.VIEWER,
            FileAssetStatus.AVAILABLE,
            ProjectStatus.ACTIVE,
        )
    )

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield auth_session

    monkeypatch.delitem(app.dependency_overrides, require_file_asset_reader, raising=False)
    monkeypatch.delitem(app.dependency_overrides, require_file_asset_writer, raising=False)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, get_auth_db_session, override_auth_db_session)
    monkeypatch.setattr(
        "backend.app.api.xlsx_csv_transformation.admit_xlsx_csv_transformation",
        admit,
    )

    status_response = test_client.get(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations/{transformation.id}"
    )
    denied_submission = test_client.post(
        f"/files/{transformation.source_file_asset_id}/xlsx-csv-transformations",
        json={"worksheet_id": str(transformation.worksheet_id)},
        headers={"Idempotency-Key": "reader-attempt"},
    )

    assert status_response.status_code == 200
    assert denied_submission.status_code == 403
    admit.assert_not_awaited()
