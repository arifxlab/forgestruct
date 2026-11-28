import pytest
from backend.app.main import app
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    """Provide a test client with application lifespan management."""

    with TestClient(app) as test_client:
        yield test_client


def test_liveness_endpoint(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_readiness_endpoint(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "services": {
            "database": "available",
            "redis": "available",
        },
    }
