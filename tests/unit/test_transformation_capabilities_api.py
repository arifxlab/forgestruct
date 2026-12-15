from collections.abc import AsyncGenerator, Generator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.authorization import require_project_reader
from backend.app.main import app
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    monkeypatch.setitem(app.dependency_overrides, require_project_reader, lambda: None)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(require_project_reader, None)


def test_capability_discovery_requires_authentication() -> None:
    with TestClient(app) as test_client:
        response = test_client.get(f"/projects/{uuid4()}/transformation-capabilities")

    assert response.status_code == 401


def test_project_without_membership_cannot_discover_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid4()
    user = SimpleNamespace(id=uuid4())
    auth_session = AsyncMock(spec=AsyncSession)
    auth_session.execute.return_value.one_or_none = Mock(return_value=None)

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield auth_session

    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, get_auth_db_session, override_auth_db_session)
    try:
        with TestClient(app) as test_client:
            response = test_client.get(f"/projects/{project_id}/transformation-capabilities")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_auth_db_session, None)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_found"
    query = auth_session.execute.await_args.args[0]
    assert project_id in query.compile().params.values()
    assert user.id in query.compile().params.values()


def test_capability_contract_lists_registry_formats_and_metadata(
    client: TestClient,
) -> None:
    project_id = uuid4()

    response = client.get(
        f"/projects/{project_id}/transformation-capabilities?source_format=xlsx"
    )

    capabilities = XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities(source_format="xlsx")
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "identifier": capability.identifier,
                "source_format": capability.source_format.value,
                "target_format": capability.target_format.value,
                "output_extension": capability.output_extension,
                "output_media_type": capability.output_media_type,
            }
            for capability in capabilities
        ],
        "source_formats": ["xlsx"],
        "target_formats": ["csv", "json"],
    }


def test_capability_discovery_exposes_csv_to_json_from_registry(client: TestClient) -> None:
    response = client.get(
        f"/projects/{uuid4()}/transformation-capabilities?source_format=csv"
    )

    capabilities = XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities(source_format="csv")
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "identifier": capability.identifier,
                "source_format": capability.source_format.value,
                "target_format": capability.target_format.value,
                "output_extension": capability.output_extension,
                "output_media_type": capability.output_media_type,
            }
            for capability in capabilities
        ],
        "source_formats": ["csv"],
        "target_formats": ["json", "xlsx", "html"],
    }


def test_capability_discovery_exposes_json_to_csv_from_registry(client: TestClient) -> None:
    response = client.get(f"/projects/{uuid4()}/transformation-capabilities?source_format=json")

    capabilities = XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities(source_format="json")
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "identifier": capability.identifier,
                "source_format": capability.source_format.value,
                "target_format": capability.target_format.value,
                "output_extension": capability.output_extension,
                "output_media_type": capability.output_media_type,
            }
            for capability in capabilities
        ],
        "source_formats": ["json"],
        "target_formats": ["csv", "xlsx", "html"],
    }


def test_unsupported_format_filter_is_rejected(client: TestClient) -> None:
    response = client.get(
        f"/projects/{uuid4()}/transformation-capabilities?source_format=pptx"
    )

    assert response.status_code == 422


def test_supported_formats_without_a_registered_pair_return_no_capabilities(
    client: TestClient,
) -> None:
    response = client.get(
        f"/projects/{uuid4()}/transformation-capabilities"
        "?source_format=xlsx&target_format=pdf"
    )

    assert response.status_code == 200
    assert response.json() == {"items": [], "source_formats": [], "target_formats": []}