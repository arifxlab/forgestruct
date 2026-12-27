import re

import pytest
from backend.app.main import app
from fastapi.testclient import TestClient

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture
def client() -> TestClient:
    """Provide a client without starting application services."""

    return TestClient(app)


def test_openapi_document_is_served_without_authentication(client: TestClient) -> None:
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    document = response.json()
    assert document["openapi"].startswith("3.")
    assert document["info"]["title"] == "ForgeStruct API"
    assert document["info"]["version"] == "0.1.0"


def test_served_document_is_the_one_that_generates_frontend_types(client: TestClient) -> None:
    # scripts/export_openapi.py exports app.openapi() for the frontend type check.
    assert client.get("/openapi.json").json() == app.openapi()


def test_document_describes_core_operations_with_unique_ids(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert "get" in paths["/health/live"]
    assert "get" in paths["/health/ready"]
    assert "post" in paths["/auth/login"]
    operation_ids = [
        operation["operationId"]
        for path in paths.values()
        for method, operation in path.items()
        if method in HTTP_METHODS
    ]
    assert len(operation_ids) == len(set(operation_ids))


def test_interactive_documentation_loads_the_served_document(client: TestClient) -> None:
    response = client.get("/docs")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "ForgeStruct API" in response.text
    assert "'/openapi.json'" in response.text


def test_paths_carry_no_deployment_or_version_prefix(client: TestClient) -> None:
    """Protect the paths existing clients use; see "API versioning" in docs/ARCHITECTURE.md."""

    paths = client.get("/openapi.json").json()["paths"]

    assert paths
    assert [path for path in paths if re.match(r"/(api|v\d+)(/|$)", path)] == []
    assert client.get("/api/v1/health/live").status_code == 404
