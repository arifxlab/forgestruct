import logging
from contextvars import ContextVar
from time import perf_counter
from uuid import UUID, uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.core.error_responses import build_error_response
from backend.app.core.exception_reporting import ExceptionDescription, describe_exception

_request_id_context: ContextVar[str | None] = ContextVar(
    "forgestruct_request_id",
    default=None,
)
_log_context: ContextVar[dict[str, str] | None] = ContextVar(
    "forgestruct_log_context", default=None
)
_source_address_context: ContextVar[str | None] = ContextVar(
    "forgestruct_source_address", default=None
)

logger = logging.getLogger("forgestruct.requests")


def get_request_id() -> str | None:
    """Return the correlation ID associated with the current request."""

    return _request_id_context.get()


def get_source_address() -> str | None:
    """Return the client address that the trusted proxy reported for this request."""

    return _source_address_context.get()


def get_log_context() -> dict[str, str]:
    """Return the safe operational identifiers associated with this request."""

    return dict(_log_context.get() or {})


def set_log_context(**fields: str) -> None:
    """Add trusted operational identifiers to the current request context."""

    current = get_log_context()
    current.update(fields)
    _log_context.set(current)


def resolve_request_id(headers: list[tuple[bytes, bytes]]) -> str:
    """Accept a valid UUID request ID or generate a new one."""

    for name, value in headers:
        if name.lower() == b"x-request-id":
            try:
                supplied_id = value.decode("ascii")
                return str(UUID(supplied_id))
            except (UnicodeDecodeError, ValueError):
                break

    return str(uuid4())


class RequestContextMiddleware:
    """Attach a validated correlation ID to each HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = resolve_request_id(scope.get("headers", []))
        token = _request_id_context.set(request_id)
        log_context_token = _log_context.set({})
        client = scope.get("client")
        source_token = _source_address_context.set(client[0] if client else None)

        method = scope.get("method", "UNKNOWN")
        path = scope.get("path", "/")
        started_at = perf_counter()
        status_code = 500
        response_started = False
        failure: ExceptionDescription | None = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started

            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_started = True

                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() != b"x-request-id"
                ]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}

            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)

        except Exception as exc:
            failure = describe_exception(exc)

            if response_started:
                raise

            error_response = build_error_response(
                status_code=500,
                code="internal_server_error",
                message="An unexpected error occurred.",
                request_id=request_id,
            )

            await error_response(
                scope,
                receive,
                send_with_request_id,
            )

        finally:
            duration_ms = round((perf_counter() - started_at) * 1000, 2)

            log_level = logging.ERROR if failure is not None or status_code >= 500 else logging.INFO

            logger.log(
                log_level,
                "HTTP request completed",
                extra={
                    "event": "http_request_completed",
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    **(failure if failure is not None else {}),
                },
            )

            _request_id_context.reset(token)
            _log_context.reset(log_context_token)
            _source_address_context.reset(source_token)
