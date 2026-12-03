from collections.abc import AsyncGenerator
from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
)
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    UnsupportedDocumentFormatError,
)
from backend.app.services.pdf_extraction_persistence import (
    PdfExtractionAlreadyExistsError,
)
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client() -> AsyncGenerator[TestClient, None]:
    """Provide an API client with an isolated database dependency."""

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_db_session] = override_get_db_session

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.pop(get_db_session, None)


@pytest.fixture
def extraction_id():
    return uuid4()


@pytest.fixture
def file_asset_id():
    return uuid4()


def make_extraction(extraction_id, file_asset_id):
    return SimpleNamespace(
        id=extraction_id,
        file_asset_id=file_asset_id,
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


def test_pdf_extraction_returns_created_response(
    client: TestClient,
    extraction_id,
    file_asset_id,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extraction = make_extraction(extraction_id, file_asset_id)
    process_mock = AsyncMock(return_value=extraction)

    monkeypatch.setattr(
        "backend.app.api.pdf_extraction.process_file_asset_pdf",
        process_mock,
    )

    response = client.post(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 201
    assert response.json() == {
        "id": str(extraction_id),
        "file_asset_id": str(file_asset_id),
        "title": "Test document",
        "author": "ForgeStruct",
        "subject": "API integration test",
        "creator": "Test suite",
        "producer": "pypdf",
        "page_count": 2,
        "pages": [
            {"page_number": 1, "text": "First page."},
            {"page_number": 2, "text": "Second page."},
        ],
    }

    process_mock.assert_awaited_once()


def test_pdf_extraction_returns_persisted_response(
    client: TestClient,
    extraction_id,
    file_asset_id,
) -> None:
    extraction = make_extraction(extraction_id, file_asset_id)
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = extraction

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session

    response = client.get(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 200
    assert response.json()["id"] == str(extraction_id)
    assert response.json()["pages"] == [
        {"page_number": 1, "text": "First page."},
        {"page_number": 2, "text": "Second page."},
    ]
    session.scalar.assert_awaited_once()


def test_pdf_extraction_returns_not_found_when_no_persisted_result(
    client: TestClient,
    file_asset_id,
) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = None

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    app.dependency_overrides[get_db_session] = override_get_db_session

    response = client.get(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == 404
    session.scalar.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_error_code"),
    [
        (
            FileAssetNotFoundError("missing"),
            404,
            "resource_not_found",
        ),
        (
            FileAssetNotAvailableError("unavailable"),
            409,
            "conflict",
        ),
        (
            PdfExtractionAlreadyExistsError("duplicate"),
            409,
            "conflict",
        ),
        (
            UnsupportedDocumentFormatError("not PDF"),
            415,
            "unsupported_media_type",
        ),
        (
            InvalidPdfError("invalid"),
            422,
            "unprocessable_entity",
        ),
        (
            EncryptedPdfError("encrypted"),
            422,
            "unprocessable_entity",
        ),
    ],
)
def test_pdf_extraction_maps_domain_errors_to_http_responses(
    client: TestClient,
    file_asset_id,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_status: int,
    expected_error_code: str,
) -> None:
    process_mock = AsyncMock(side_effect=error)

    monkeypatch.setattr(
        "backend.app.api.pdf_extraction.process_file_asset_pdf",
        process_mock,
    )

    response = client.post(f"/files/{file_asset_id}/pdf-extraction")

    assert response.status_code == expected_status
    assert response.json() == {
        "error": {
            "code": expected_error_code,
            "message": HTTPStatus(expected_status).phrase,
            "request_id": response.headers["x-request-id"],
            "details": None,
        }
    }


def test_pdf_extraction_rejects_invalid_asset_uuid(
    client: TestClient,
) -> None:
    response = client.post("/files/not-a-uuid/pdf-extraction")

    assert response.status_code == 422
