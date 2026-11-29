import pytest
from backend.app.schemas.errors import (
    ErrorBody,
    ErrorDetail,
    ErrorResponse,
)
from pydantic import ValidationError


def test_creates_standard_error_response() -> None:
    response = ErrorResponse(
        error=ErrorBody(
            code="resource_not_found",
            message="The requested resource was not found.",
            request_id="12345678-1234-5678-1234-567812345678",
        )
    )

    assert response.model_dump() == {
        "error": {
            "code": "resource_not_found",
            "message": "The requested resource was not found.",
            "request_id": "12345678-1234-5678-1234-567812345678",
            "details": None,
        }
    }


def test_supports_structured_error_details() -> None:
    response = ErrorResponse(
        error=ErrorBody(
            code="validation_error",
            message="The submitted data is invalid.",
            details=[
                ErrorDetail(
                    field="email",
                    message="A valid email address is required.",
                )
            ],
        )
    )

    assert response.error.details is not None
    assert response.error.details[0].field == "email"
    assert response.error.details[0].message == ("A valid email address is required.")


def test_request_id_is_optional() -> None:
    error = ErrorBody(
        code="internal_server_error",
        message="An unexpected error occurred.",
    )

    assert error.request_id is None


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "", "message": "Invalid"},
        {"code": "invalid", "message": ""},
        {"code": "invalid", "message": "Invalid", "unexpected": "value"},
    ],
)
def test_rejects_invalid_error_body(payload: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        ErrorBody.model_validate(payload)


def test_rejects_empty_error_detail_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorDetail(
            field="",
            message="A field is required.",
        )
