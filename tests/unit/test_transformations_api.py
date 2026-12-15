from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus, ProcessingOperationStatus
from backend.app.services.xlsx_csv_transformation_admission import (
    TransformationIdempotencyConflictError,
    XlsxCsvTransformationAdmissionError,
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


def build_records() -> tuple[SimpleNamespace, ...]:
    file_asset_id = uuid4()
    project_id = uuid4()
    operation_id = uuid4()
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    transformation = SimpleNamespace(
        id=uuid4(),
        source_file_asset_id=file_asset_id,
        transformation_identifier="json-to-html",
        transformation_options={"encoding": "utf-8-sig"},
        worksheet_id=None,
        processing_operation_id=operation_id,
        output_file_asset_id=None,
        created_at=now,
        updated_at=now,
    )
    operation = SimpleNamespace(
        id=operation_id,
        file_asset_id=file_asset_id,
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
        last_error_code=None,
    )
    source_asset = SimpleNamespace(project_id=project_id)
    return transformation, None, operation, source_asset, None


def result_for_records(records: object) -> SimpleNamespace:
    return SimpleNamespace(one_or_none=Mock(return_value=records))


def test_post_submits_registered_transformation_and_returns_queued_state(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    records = build_records()
    transformation = records[0]
    admit = AsyncMock(return_value=transformation)
    monkeypatch.setattr(
        "backend.app.api.transformations.admit_registered_transformation",
        admit,
    )
    session.execute.return_value = result_for_records(records)

    response = test_client.post(
        f"/files/{transformation.source_file_asset_id}/transformations",
        json={
            "transformation_identifier": "json-to-html",
            "options": {"encoding": "utf-8-sig"},
        },
        headers={"Idempotency-Key": "generic-transform-1"},
    )

    assert response.status_code == 202
    assert response.json()["transformation_identifier"] == "json-to-html"
    assert response.json()["transformation_options"] == {"encoding": "utf-8-sig"}
    assert response.json()["processing_operation_status"] == "pending"
    assert response.json()["output_file_asset"] is None
    admit.assert_awaited_once_with(
        session,
        source_file_asset_id=transformation.source_file_asset_id,
        transformation_identifier="json-to-html",
        idempotency_key="generic-transform-1",
        options={"encoding": "utf-8-sig"},
        worksheet_id=None,
    )


def test_get_is_scoped_to_the_requested_source_file(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    session.execute.return_value = result_for_records(None)

    response = test_client.get(f"/files/{uuid4()}/transformations/{uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_found"


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (TransformationIdempotencyConflictError("conflict"), 409),
        (XlsxCsvTransformationAdmissionError("invalid"), 422),
    ],
)
def test_post_returns_safe_admission_errors(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_status: int,
) -> None:
    test_client, _ = client
    admit = AsyncMock(side_effect=error)
    monkeypatch.setattr(
        "backend.app.api.transformations.admit_registered_transformation",
        admit,
    )

    response = test_client.post(
        f"/files/{uuid4()}/transformations",
        json={"transformation_identifier": "json-to-html", "options": {}},
        headers={"Idempotency-Key": "generic-transform-error"},
    )

    assert response.status_code == expected_status
    assert response.json()["error"]["message"] in {"Conflict", "Unprocessable Entity"}


def test_response_output_metadata_requires_available_asset() -> None:
    from backend.app.api.transformations import _build_transformation_response

    transformation, worksheet, operation, source_asset, output_asset = build_records()
    output_asset = SimpleNamespace(
        id=uuid4(),
        project_id=source_asset.project_id,
        original_filename="report.html",
        original_extension=".html",
        declared_media_type="text/html",
        size_bytes=123,
        sha256="a" * 64,
        status=FileAssetStatus.AVAILABLE,
        created_at=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
    )
    transformation.output_file_asset_id = output_asset.id
    response = _build_transformation_response(
        (transformation, worksheet, operation, source_asset, output_asset)
    )

    assert response.output_file_asset is not None
    assert response.output_file_asset.original_filename == "report.html"
    assert response.output_file_asset.declared_media_type == "text/html"


def test_submission_status_and_download_require_authentication() -> None:
    with TestClient(app) as test_client:
        file_asset_id = uuid4()
        transformation_id = uuid4()
        submission = test_client.post(
            f"/files/{file_asset_id}/transformations",
            json={"transformation_identifier": "csv-to-html", "options": {}},
            headers={"Idempotency-Key": "unauthenticated"},
        )
        status_response = test_client.get(
            f"/files/{file_asset_id}/transformations/{transformation_id}"
        )
        content_response = test_client.get(
            f"/files/{file_asset_id}/transformations/{transformation_id}/content"
        )

    assert submission.status_code == 401
    assert status_response.status_code == 401
    assert content_response.status_code == 401
