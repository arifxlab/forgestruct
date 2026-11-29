import logging
from contextvars import ContextVar
from time import perf_counter
from uuid import UUID, uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_request_id_context: ContextVar[str | None] = ContextVar(
    "forgestruct_request_id",
    default=None,
)

logger = logging.getLogger("forgestruct.requests")


def get_request_id() -> str | None:
    """Return the correlation ID associated with the current request."""

    return _request_id_context.get()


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

        method = scope.get("method", "UNKNOWN")
        path = scope.get("path", "/")
        started_at = perf_counter()
        status_code = 500
        response_started = False
        exception_type: str | None = None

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
            exception_type = type(exc).__name__

            if response_started:
                raise

            body = b"Internal Server Error"

            await send_with_request_id(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send(
                {
                    "type": "http.response.body",
                    "body": body,
                    "more_body": False,
                }
            )
        finally:
            duration_ms = round((perf_counter() - started_at) * 1000, 2)

            log_level = (
                logging.ERROR if exception_type is not None or status_code >= 500 else logging.INFO
            )

            logger.log(
                log_level,
                "HTTP request completed",
                extra={
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    **({"exception_type": exception_type} if exception_type is not None else {}),
                },
            )

            _request_id_context.reset(token)
