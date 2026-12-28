import logging

from backend.app.core.exceptions import PublicHTTPException, register_exception_handlers
from backend.app.core.request_context import RequestContextMiddleware
from backend.app.main import app as production_app
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


def create_test_app(*, request_context: bool = False) -> FastAPI:
    """Create an isolated application with centralized exception handlers."""

    application = FastAPI()
    register_exception_handlers(application)

    @application.get("/items")
    async def read_items(quantity: int) -> dict[str, int]:
        return {"quantity": quantity}

    @application.get("/http-error")
    async def raise_http_error() -> None:
        raise HTTPException(
            status_code=404,
            detail="Sensitive internal information",
        )

    @application.get("/public-error")
    async def raise_public_error() -> None:
        raise PublicHTTPException(409, code="batch_file_rejected", message="The batch is full.")

    @application.get("/failure")
    async def raise_unexpected_error() -> None:
        raise RuntimeError("Sensitive exception message")

    if request_context:
        application.add_middleware(RequestContextMiddleware)

    return application


def test_http_exception_returns_standard_error_response() -> None:
    application = create_test_app()

    with TestClient(application) as client:
        response = client.get("/http-error")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "resource_not_found",
            "message": "Not Found",
            "request_id": None,
            "details": None,
        }
    }

    assert "Sensitive internal information" not in response.text


def test_only_a_public_exception_shows_its_message() -> None:
    with TestClient(create_test_app()) as client:
        response = client.get("/public-error")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "batch_file_rejected"
    assert response.json()["error"]["message"] == "The batch is full."


def test_validation_exception_returns_structured_details() -> None:
    application = create_test_app()
    sensitive_value = "private-user-input-93821"

    with TestClient(application) as client:
        response = client.get(
            "/items",
            params={"quantity": sensitive_value},
        )

    assert response.status_code == 422

    payload = response.json()

    assert payload["error"]["code"] == "validation_error"
    assert payload["error"]["message"] == ("The submitted request contains invalid data.")
    assert payload["error"]["request_id"] is None
    assert payload["error"]["details"] == [
        {
            "field": "query.quantity",
            "message": "The supplied value is invalid.",
        }
    ]

    assert sensitive_value not in response.text


def test_unexpected_exception_returns_safe_internal_error(
    caplog,
) -> None:
    application = create_test_app()

    with (
        caplog.at_level(
            logging.ERROR,
            logger="forgestruct.exceptions",
        ),
        TestClient(
            application,
            raise_server_exceptions=False,
        ) as client,
    ):
        response = client.get("/failure")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_server_error",
            "message": "An unexpected error occurred.",
            "request_id": None,
            "details": None,
        }
    }

    assert "Sensitive exception message" not in response.text

    exception_logs = [
        record for record in caplog.records if record.name == "forgestruct.exceptions"
    ]

    assert len(exception_logs) == 1
    assert exception_logs[0].exception_type == "RuntimeError"
    assert "Sensitive exception message" not in exception_logs[0].getMessage()


def test_http_error_preserves_request_id() -> None:
    application = create_test_app(request_context=True)
    request_id = "12345678-1234-5678-1234-567812345678"

    with TestClient(application) as client:
        response = client.get(
            "/http-error",
            headers={"X-Request-ID": request_id},
        )

    assert response.status_code == 404
    assert response.headers["x-request-id"] == request_id
    assert response.json()["error"]["request_id"] == request_id


def test_unexpected_exception_uses_standard_error_contract(
    caplog,
) -> None:
    application = create_test_app(request_context=True)
    request_id = "12345678-1234-5678-1234-567812345678"

    with (
        caplog.at_level(
            logging.ERROR,
            logger="forgestruct.requests",
        ),
        TestClient(
            application,
            raise_server_exceptions=False,
        ) as client,
    ):
        response = client.get(
            "/failure",
            headers={"X-Request-ID": request_id},
        )

    assert response.status_code == 500
    assert response.headers["x-request-id"] == request_id

    assert response.json() == {
        "error": {
            "code": "internal_server_error",
            "message": "An unexpected error occurred.",
            "request_id": request_id,
            "details": None,
        }
    }

    assert "Sensitive exception message" not in response.text

    request_logs = [
        record
        for record in caplog.records
        if record.name == "forgestruct.requests" and record.getMessage() == "HTTP request completed"
    ]

    assert len(request_logs) == 1
    assert request_logs[0].exception_type == "RuntimeError"
    assert request_logs[0].request_id == request_id
    assert request_logs[0].status_code == 500


def test_production_application_uses_the_standard_error_contract() -> None:
    client = TestClient(production_app)

    missing = client.get("/no-such-route")
    wrong_method = client.post("/health/live")

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "resource_not_found"
    assert missing.json()["error"]["request_id"] == missing.headers["x-request-id"]
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"
