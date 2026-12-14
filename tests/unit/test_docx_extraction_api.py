from collections.abc import AsyncGenerator, Generator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.services.processing_operation_admission import (
    DocxExtractionAlreadyExistsError,
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
)
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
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


def make_operation(operation_id: UUID, file_asset_id: UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=operation_id,
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.DOCX_EXTRACTION,
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
        last_error_code=None,
        created_at=datetime(2026, 12, 7, 16, 30, tzinfo=UTC),
        updated_at=datetime(2026, 12, 7, 16, 30, tzinfo=UTC),
    )


def make_extraction(extraction_id: UUID, file_asset_id: UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=extraction_id,
        file_asset_id=file_asset_id,
        processing_operation_id=None,
        source_sha256=None,
        extractor_version="legacy",
        created_at=datetime(2026, 12, 7, 16, 30, tzinfo=UTC),
        title="DOCX API test",
        subject="DOCX results",
        author="ForgeStruct",
        keywords=None,
        comments=None,
        category=None,
        content_status=None,
        identifier=None,
        language=None,
        last_modified_by=None,
        last_printed=None,
        document_created_at=None,
        document_modified_at=None,
        revision=1,
        version=None,
        blocks=[
            SimpleNamespace(
                sequence_number=0,
                block_type="heading",
                style="Heading 1",
                text="Heading",
                table_data=None,
            ),
            SimpleNamespace(
                sequence_number=1,
                block_type="table",
                style=None,
                text="",
                table_data=[["Name", "Value"]],
            ),
        ],
    )


def test_docx_extraction_admits_a_durable_operation(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_client, session = client
    file_asset_id = uuid4()
    operation = make_operation(uuid4(), file_asset_id)
    admit = AsyncMock(return_value=operation)
    monkeypatch.setattr("backend.app.api.docx_extraction.admit_docx_extraction", admit)

    response = test_client.post(f"/files/{file_asset_id}/docx-extraction")

    assert response.status_code == 202
    assert response.json()["id"] == str(operation.id)
    assert response.json()["operation_type"] == "docx_extraction"
    admit.assert_awaited_once_with(session, file_asset_id)


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (ProcessingAssetNotFoundError("missing"), 404),
        (ProcessingAssetNotAvailableError("unavailable"), 409),
        (DocxExtractionAlreadyExistsError("duplicate"), 409),
        (ProcessingOperationAlreadyExistsError("duplicate"), 409),
    ],
)
def test_docx_admission_maps_expected_errors(
    client: tuple[TestClient, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected_status: int,
) -> None:
    test_client, _session = client
    monkeypatch.setattr(
        "backend.app.api.docx_extraction.admit_docx_extraction",
        AsyncMock(side_effect=error),
    )

    response = test_client.post(f"/files/{uuid4()}/docx-extraction")

    assert response.status_code == expected_status


def test_docx_extraction_retrieves_persisted_metadata_and_ordered_blocks(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    file_asset_id = uuid4()
    extraction = make_extraction(uuid4(), file_asset_id)
    session.scalar.return_value = extraction

    response = test_client.get(f"/files/{file_asset_id}/docx-extraction")

    assert response.status_code == 200
    assert response.json()["title"] == "DOCX API test"
    assert response.json()["extractor_version"] == "legacy"
    assert response.json()["processing_operation_id"] is None
    assert response.json()["blocks"] == [
        {
            "sequence_number": 0,
            "block_type": "heading",
            "style": "Heading 1",
            "text": "Heading",
            "table_data": None,
        },
        {
            "sequence_number": 1,
            "block_type": "table",
            "style": None,
            "text": "",
            "table_data": [["Name", "Value"]],
        },
    ]


def test_docx_extraction_returns_not_found_when_no_result_exists(
    client: tuple[TestClient, AsyncMock],
) -> None:
    test_client, session = client
    session.scalar.return_value = None

    response = test_client.get(f"/files/{uuid4()}/docx-extraction")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_docx_admission_and_result_retrieval_require_authentication() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        admission = await client.post(f"/files/{uuid4()}/docx-extraction")
        result = await client.get(f"/files/{uuid4()}/docx-extraction")

    assert admission.status_code == 401
    assert result.status_code == 401
