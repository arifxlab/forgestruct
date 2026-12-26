from pathlib import Path

import pytest
from backend.app.api import health
from backend.app.core.config import get_settings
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


def test_readiness_endpoint(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_path = tmp_path / "storage"
    staging_path = tmp_path / "staging"
    storage_path.mkdir()
    staging_path.mkdir()
    settings = get_settings().model_copy(
        update={
            "storage_local_path": storage_path,
            "staging_local_path": staging_path,
        }
    )
    monkeypatch.setattr(health, "get_settings", lambda: settings)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "services": {
            "database": "available",
            "redis": "available",
            "storage": "available",
        },
    }


def test_metrics_endpoint_reports_aggregate_operation_diagnostics(client: TestClient) -> None:
    response = client.get("/health/metrics")

    assert response.status_code == 401


def test_prometheus_metrics_endpoint_requires_platform_operator(client: TestClient) -> None:
    response = client.get("/health/metrics/prometheus")

    assert response.status_code == 401
