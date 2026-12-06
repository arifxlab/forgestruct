from collections.abc import Mapping

from fastapi.responses import JSONResponse

from backend.app.schemas.errors import ErrorBody, ErrorDetail, ErrorResponse


def build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None,
    details: list[ErrorDetail] | None = None,
    additional_headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Build a standardized JSON error response."""

    payload = ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            request_id=request_id,
            details=details,
        )
    )

    headers: dict[str, str] = {}

    if request_id is not None:
        headers["X-Request-ID"] = request_id
    if additional_headers is not None:
        headers.update(additional_headers)

    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )
