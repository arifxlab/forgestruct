import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from backend.app.core.disk_capacity import is_disk_full_error
from backend.app.core.error_responses import build_error_response
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.request_context import get_request_id
from backend.app.core.security_events import log_refused_status
from backend.app.schemas.errors import ErrorDetail
from backend.app.staging.exceptions import StagingError
from backend.app.storage.local import StorageError

logger = logging.getLogger("forgestruct.exceptions")


class PublicHTTPException(StarletteHTTPException):
    """An error whose code and message are written for the client.

    The detail of any other HTTPException is replaced by a standard phrase, so that no internal
    text can leak by accident. Pass only fixed messages here, never text from another error.
    """

    def __init__(self, status_code: int, *, code: str, message: str) -> None:
        super().__init__(status_code=status_code, detail=message)
        self.code = code


def insufficient_storage(error: BaseException) -> PublicHTTPException:
    """Report a full volume as 507, and log it once for the operator."""

    logger.error(
        "A volume has too little free space",
        extra={"event": "storage_capacity_exhausted", **describe_exception(error)},
    )
    return PublicHTTPException(
        507,
        code="insufficient_storage",
        message="The server has too little free storage for this request.",
    )


def _safe_http_error_message(status_code: int) -> str:
    """Return a safe standard message for an HTTP status code."""

    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "The request could not be completed."


def register_exception_handlers(app: FastAPI) -> None:
    """Register centralized handlers for expected and unexpected API errors."""

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        log_refused_status(exc.status_code, method=request.method, path=request.url.path)

        if isinstance(exc, PublicHTTPException):
            return build_error_response(
                status_code=exc.status_code,
                code=exc.code,
                message=exc.detail,
                request_id=get_request_id(),
            )

        code_by_status = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "resource_not_found",
            405: "method_not_allowed",
            408: "request_timeout",
            409: "conflict",
            413: "payload_too_large",
            415: "unsupported_media_type",
            422: "unprocessable_entity",
            429: "rate_limit_exceeded",
        }

        return build_error_response(
            status_code=exc.status_code,
            code=code_by_status.get(exc.status_code, "http_error"),
            message=_safe_http_error_message(exc.status_code),
            request_id=get_request_id(),
            additional_headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        details: list[ErrorDetail] = []

        for error in exc.errors():
            location = error.get("loc", ())
            field = ".".join(str(part) for part in location)

            details.append(
                ErrorDetail(
                    field=field or "request",
                    message="The supplied value is invalid.",
                )
            )

        return build_error_response(
            status_code=422,
            code="validation_error",
            message="The submitted request contains invalid data.",
            request_id=get_request_id(),
            details=details,
        )

    @app.exception_handler(OSError)
    @app.exception_handler(StagingError)
    @app.exception_handler(StorageError)
    async def handle_storage_exception(request: Request, exc: Exception) -> JSONResponse:
        if not is_disk_full_error(exc):
            raise exc
        failure = insufficient_storage(exc)
        return build_error_response(
            status_code=failure.status_code,
            code=failure.code,
            message=failure.detail,
            request_id=get_request_id(),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        request_id = get_request_id()

        logger.error(
            "Unhandled application exception",
            extra={
                "event": "unhandled_http_exception",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                **describe_exception(exc),
            },
        )

        return build_error_response(
            status_code=500,
            code="internal_server_error",
            message="An unexpected error occurred.",
            request_id=request_id,
        )
