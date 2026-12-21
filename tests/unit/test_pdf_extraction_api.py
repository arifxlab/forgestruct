from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.app.core.authorization import (
    require_file_asset_reader,
    require_file_asset_writer,
    require_processing_operation_reader,
)
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.services.processing_operation_admission import (
    PdfExtractionAlreadyExistsError,
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
)
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client() -> AsyncGenerator[tuple[TestClient, AsyncMock], None]:
    session = AsyncMock(spec=AsyncSession)

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[require_processing_operation_reader] = lambda: None

    try:
        with TestClient(app) as test_client:
            yield test_client, session
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(require_processing_operation_reader, None)


def make_operation(operation_id, file_asset_id) -> SimpleNamespace:
    return SimpleNamespace(
        id=operation_id,
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
        last_error_code=None,
        created_at=datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
        updated_at=datetime(2025, 1, 3, 4, 5, 6, tzinfo=UTC),
    )


def make_extraction(extraction_id, file_asset_id) -> SimpleNamespace:
    return SimpleNamespace(
        id=extraction_id,
        file_asset_id=file_asset_id,
        processing_operation_id=None,
        source_sha256=None,
        extractor_version="legacy",
        created_at=datetime(2026, 12, 7, 16, 30, tzinfo=UTC),
        title="Test document",
        author="ForgeStruct",
        subject="API integration test",
        creator="Test suite",
        producer="pypdf",
        page_count=2,
        pages=[
            SimpleNamespace(page_number=1, text="First page."),
            SimpleNamespace(page_number=2, text="Second page."),
        ],
    )


def test_pdf_extraction_admits_operation(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    operation_id = uuid4()
    file_asset_id = uuid4()
    operation = make_operation(operation_id, file_asset_id)
    admit_mock = AsyncMock(return_value=operation)
    monkeypatch.setattr("backend.app.api.pdf_extraction.admit_pdf_extraction", admit_mock)

    response = test_client.post(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 202
    assert response.json() == {
        "id": str(operation_id),
        "file_asset_id": str(file_asset_id),
        "operation_type": ProcessingOperationType.PDF_EXTRACTION.value,
        "status": ProcessingOperationStatus.PENDING.value,
        "attempt_count": 0,
        "last_error_code": None,
        "created_at": operation.created_at.isoformat().replace("+00:00", "Z"),
        "updated_at": operation.updated_at.isoformat().replace("+00:00", "Z"),
    }
    admit_mock.assert_awaited_once_with(session, file_asset_id)


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_error_code"),
    [
        (ProcessingAssetNotFoundError("missing"), 404, "resource_not_found"),
        (ProcessingAssetNotAvailableError("unavailable"), 409, "conflict"),
        (PdfExtractionAlreadyExistsError("duplicate"), 409, "conflict"),
        (ProcessingOperationAlreadyExistsError("duplicate operation"), 409, "conflict"),
    ],
)
def test_pdf_extraction_maps_admission_errors_to_http_responses(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_status: int,
    expected_error_code: str,
) -> None:
    test_client, _ = client
    file_asset_id = uuid4()
    admit_mock = AsyncMock(side_effect=error)
    monkeypatch.setattr("backend.app.api.pdf_extraction.admit_pdf_extraction", admit_mock)

    response = test_client.post(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == expected_status
    assert response.json() == {
        "error": {
            "code": expected_error_code,
            "message": HTTPStatus(expected_status).phrase,
            "request_id": response.headers["x-request-id"],
            "details": None,
        }
    }
    admit_mock.assert_awaited_once()


def test_get_processing_operation_returns_public_status(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    operation_id = uuid4()
    file_asset_id = uuid4()
    operation = make_operation(operation_id, file_asset_id)
    session.get.return_value = operation

    response = test_client.get(f"/processing-operations/{operation_id}")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(operation_id),
        "file_asset_id": str(file_asset_id),
        "project_id": None,
        "reconstruction_job_id": None,
        "operation_type": ProcessingOperationType.PDF_EXTRACTION.value,
        "status": ProcessingOperationStatus.PENDING.value,
        "attempt_count": 0,
        "last_error_code": None,
        "created_at": operation.created_at.isoformat().replace("+00:00", "Z"),
        "updated_at": operation.updated_at.isoformat().replace("+00:00", "Z"),
    }
    session.get.assert_awaited_once_with(ProcessingOperation, operation_id)


def test_get_processing_operation_returns_not_found_for_unknown_id(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    operation_id = uuid4()
    session.get.return_value = None

    response = test_client.get(f"/processing-operations/{operation_id}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_found"
    session.get.assert_awaited_once_with(ProcessingOperation, operation_id)


def test_pdf_extraction_returns_persisted_response(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    extraction_id = uuid4()
    file_asset_id = uuid4()
    session.scalar.return_value = make_extraction(extraction_id, file_asset_id)

    response = test_client.get(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 200
    assert response.json()["id"] == str(extraction_id)
    assert response.json()["extractor_version"] == "legacy"
    assert response.json()["processing_operation_id"] is None
    assert response.json()["pages"] == [
        {"page_number": 1, "text": "First page."},
        {"page_number": 2, "text": "Second page."},
    ]
    session.scalar.assert_awaited_once()


def test_pdf_extraction_returns_not_found_when_no_persisted_result(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    file_asset_id = uuid4()
    session.scalar.return_value = None

    response = test_client.get(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 404
    session.scalar.assert_awaited_once()


def test_pdf_extraction_rejects_invalid_asset_uuid(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, _ = client

    response = test_client.post("/files/not-a-uuid/pdf-extraction")

    assert response.status_code == 422
