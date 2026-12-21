from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime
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
    TransformationSourceFormatError,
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
    transformation_identifier: str = "csv-to-json",
) -> tuple[SimpleNamespace, SimpleNamespace, SimpleNamespace, SimpleNamespace | None]:
    file_asset_id = uuid4()
    project_id = uuid4()
    transformation = SimpleNamespace(
        id=uuid4(),
        source_file_asset_id=file_asset_id,
        worksheet_id=None,
        transformation_identifier=transformation_identifier,
        processing_operation_id=uuid4(),
        output_file_asset_id=output_asset.id if output_asset is not None else None,
        created_at=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
        updated_at=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
    )
    operation = SimpleNamespace(
        id=transformation.processing_operation_id,
        file_asset_id=file_asset_id,
        operation_type="xlsx_csv_transformation",
        status=operation_status,
        attempt_count=1,
        last_error_code=None,
    )
    source_asset = SimpleNamespace(project_id=project_id)
    return transformation, operation, source_asset, output_asset


def result_for_records(records: object) -> SimpleNamespace:
    return SimpleNamespace(one_or_none=Mock(return_value=records))


def test_post_admits_csv_json_options_and_returns_contract(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    transformation, operation, source, output = build_records()
    admit = AsyncMock(return_value=transformation)
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_csv_json_transformation",
        admit,
    )
    session.execute.return_value = result_for_records((transformation, operation, source, output))

    response = test_client.post(
        f"/files/{transformation.source_file_asset_id}/csv-json-transformations",
        json={"encoding": "utf-8-sig", "delimiter": ";", "has_header": False},
        headers={"Idempotency-Key": "csv-json-1"},
    )

    assert response.status_code == 202
    assert response.json()["id"] == str(transformation.id)
    assert response.json()["transformation_identifier"] == "csv-to-json"
    assert response.json()["processing_operation_status"] == "pending"
    admit.assert_awaited_once_with(
        session,
        source_file_asset_id=transformation.source_file_asset_id,
        idempotency_key="csv-json-1",
        options={"encoding": "utf-8-sig", "delimiter": ";", "has_header": False},
    )


def test_post_rejects_invalid_delimiter_before_admission(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _ = client
    admit = AsyncMock()
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_csv_json_transformation",
        admit,
    )

    response = test_client.post(
        f"/files/{uuid4()}/csv-json-transformations",
        json={"delimiter": "\n"},
        headers={"Idempotency-Key": "invalid-delimiter"},
    )

    assert response.status_code == 422
    admit.assert_not_awaited()


def test_post_admits_json_csv_options_and_returns_contract(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    transformation, operation, source, output = build_records(
        transformation_identifier="json-to-csv",
    )
    admit = AsyncMock(return_value=transformation)
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_json_csv_transformation",
        admit,
    )
    session.execute.return_value = result_for_records((transformation, operation, source, output))

    response = test_client.post(
        f"/files/{transformation.source_file_asset_id}/json-csv-transformations",
        json={"encoding": "utf-8", "delimiter": ";", "include_header": False},
        headers={"Idempotency-Key": "json-csv-1"},
    )

    assert response.status_code == 202
    assert response.json()["id"] == str(transformation.id)
    assert response.json()["transformation_identifier"] == "json-to-csv"
    assert response.json()["processing_operation_status"] == "pending"
    admit.assert_awaited_once_with(
        session,
        source_file_asset_id=transformation.source_file_asset_id,
        idempotency_key="json-csv-1",
        options={"encoding": "utf-8", "delimiter": ";", "include_header": False},
    )


def test_post_rejects_non_csv_source_format(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _ = client
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_csv_json_transformation",
        AsyncMock(side_effect=TransformationSourceFormatError("not a CSV")),
    )

    response = test_client.post(
        f"/files/{uuid4()}/csv-json-transformations",
        json={},
        headers={"Idempotency-Key": "invalid-source"},
    )

    assert response.status_code == 422


def test_status_is_scoped_to_the_csv_json_transformation(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    transformation, operation, source, output = build_records()
    session.execute.return_value = result_for_records((transformation, operation, source, output))

    response = test_client.get(
        f"/files/{transformation.source_file_asset_id}/csv-json-transformations/{transformation.id}"
    )

    assert response.status_code == 200
    assert response.json()["source_file_asset_id"] == str(transformation.source_file_asset_id)
    assert response.json()["transformation_identifier"] == "csv-to-json"
    statement = session.execute.await_args.args[0]
    assert "csv-to-json" in str(statement.compile().params.values())


def test_csv_json_routes_require_authentication() -> None:
    with TestClient(app) as test_client:
        response = test_client.post(
            f"/files/{uuid4()}/csv-json-transformations",
            json={},
            headers={"Idempotency-Key": "authentication-required"},
        )

    assert response.status_code == 401


def test_json_csv_routes_require_authentication() -> None:
    with TestClient(app) as test_client:
        create_response = test_client.post(
            f"/files/{uuid4()}/json-csv-transformations",
            json={},
            headers={"Idempotency-Key": "authentication-required"},
        )
        content_response = test_client.get(
            f"/files/{uuid4()}/json-csv-transformations/{uuid4()}/content",
        )

    assert create_response.status_code == 401
    assert content_response.status_code == 401


def test_post_rejects_non_json_source_format(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _ = client
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_json_csv_transformation",
        AsyncMock(side_effect=TransformationSourceFormatError("not JSON")),
    )

    response = test_client.post(
        f"/files/{uuid4()}/json-csv-transformations",
        json={},
        headers={"Idempotency-Key": "invalid-json-source"},
    )

    assert response.status_code == 422


def test_workspace_viewer_cannot_submit_csv_json(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, _ = client
    file_asset_id = uuid4()
    project_id = uuid4()
    user = SimpleNamespace(id=uuid4())
    auth_session = AsyncMock(spec=AsyncSession)
    auth_session.execute.return_value.one_or_none = Mock(
        return_value=(
            project_id,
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
    admit = AsyncMock()
    monkeypatch.setattr(
        "backend.app.api.csv_json_transformation.admit_csv_json_transformation",
        admit,
    )

    response = test_client.post(
        f"/files/{file_asset_id}/csv-json-transformations",
        json={},
        headers={"Idempotency-Key": "viewer-cannot-write"},
    )

    assert response.status_code == 403
    admit.assert_not_awaited()
