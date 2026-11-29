import json
import logging
from uuid import UUID

import pytest
from backend.app.core.logging import JsonFormatter
from backend.app.core.request_context import (
    RequestContextMiddleware,
    get_request_id,
)
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient


@pytest.fixture
def test_app() -> FastAPI:
    """Create an isolated application for request-context tests."""

    application = FastAPI()
    application.add_middleware(RequestContextMiddleware)

    @application.get("/context")
    async def read_context(request: Request) -> dict[str, str | None]:
        return {
            "request_id": get_request_id(),
        }

    return application


@pytest.fixture
def client(test_app: FastAPI) -> TestClient:
    return TestClient(test_app)


def test_generates_request_id_when_header_is_missing(
    client: TestClient,
) -> None:
    response = client.get("/context")

    assert response.status_code == 200

    request_id = response.headers["x-request-id"]
    assert str(UUID(request_id)) == request_id
    assert response.json()["request_id"] == request_id


def test_preserves_valid_client_request_id(client: TestClient) -> None:
    request_id = "12345678-1234-5678-1234-567812345678"

    response = client.get(
        "/context",
        headers={"X-Request-ID": request_id},
    )

    assert response.status_code == 200
    assert response.headers["x-request-id"] == request_id
    assert response.json()["request_id"] == request_id


@pytest.mark.parametrize(
    "invalid_request_id",
    [
        "not-a-uuid",
        "invalid\nrequest-id",
        "x" * 500,
    ],
)
def test_replaces_invalid_client_request_id(
    client: TestClient,
    invalid_request_id: str,
) -> None:
    response = client.get(
        "/context",
        headers={"X-Request-ID": invalid_request_id},
    )

    assert response.status_code == 200

    generated_id = response.headers["x-request-id"]
    assert str(UUID(generated_id)) == generated_id
    assert response.json()["request_id"] == generated_id
    assert generated_id != invalid_request_id


def test_generates_distinct_ids_for_separate_requests(
    client: TestClient,
) -> None:
    first_response = client.get("/context")
    second_response = client.get("/context")

    first_id = first_response.headers["x-request-id"]
    second_id = second_response.headers["x-request-id"]

    assert first_id != second_id


def test_json_formatter_includes_request_metadata() -> None:
    record = logging.LogRecord(
        name="forgestruct.requests",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="HTTP request completed",
        args=(),
        exc_info=None,
    )
    record.request_id = "12345678-1234-5678-1234-567812345678"
    record.method = "GET"
    record.path = "/health/live"
    record.status_code = 200
    record.duration_ms = 4.25

    formatted = JsonFormatter().format(record)
    payload = json.loads(formatted)

    assert payload["level"] == "INFO"
    assert payload["message"] == "HTTP request completed"
    assert payload["request_id"] == record.request_id
    assert payload["method"] == "GET"
    assert payload["path"] == "/health/live"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] == 4.25
    assert "timestamp" in payload


def test_request_id_context_is_reset_after_request(
    client: TestClient,
) -> None:
    response = client.get("/context")

    assert response.status_code == 200
    assert get_request_id() is None


def test_logs_exception_type_without_exception_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    application = FastAPI()
    application.add_middleware(RequestContextMiddleware)

    @application.get("/failure")
    async def raise_error() -> None:
        raise RuntimeError("sensitive test exception message")

    with TestClient(application, raise_server_exceptions=False) as test_client:
        response = test_client.get("/failure")

    assert response.status_code == 500

    request_logs = [record for record in caplog.records if record.name == "forgestruct.requests"]

    assert len(request_logs) == 1

    log_record = request_logs[0]
    assert log_record.levelno == logging.ERROR
    assert log_record.status_code == 500
    assert log_record.exception_type == "RuntimeError"
    assert log_record.request_id == response.headers["x-request-id"]
    assert "sensitive test exception message" not in log_record.getMessage()
