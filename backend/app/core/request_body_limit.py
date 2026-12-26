from collections.abc import Sequence

from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.core.error_responses import build_error_response
from backend.app.core.request_context import get_request_id


class RequestBodyLimitMiddleware:
    """Bound request bodies before FastAPI parses JSON or multipart uploads."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_request_body_bytes: int,
        max_upload_size_bytes: int,
    ) -> None:
        self.app = app
        self.max_request_body_bytes = max_request_body_bytes
        self.max_upload_request_body_bytes = max_upload_size_bytes + max_request_body_bytes

    @staticmethod
    def _is_upload_request(scope: Scope) -> bool:
        if scope.get("method") != "POST":
            return False

        # The proxy deployment sets a root path, which the ASGI path includes.
        path = scope.get("path", "")
        root_path = scope.get("root_path", "").rstrip("/")
        if root_path and path.startswith(f"{root_path}/"):
            path = path[len(root_path) :]
        segments = path.rstrip("/").split("/")
        return (
            len(segments) == 4
            and segments[1] == "projects"
            and bool(segments[2])
            and segments[3] == "files"
        )

    @staticmethod
    def _content_length(headers: Sequence[tuple[bytes, bytes]]) -> int | None:
        values = [value for name, value in headers if name.lower() == b"content-length"]
        if not values:
            return None
        if len(values) != 1 or not values[0].isdigit():
            raise ValueError("Invalid Content-Length header.")
        return int(values[0])

    async def _reject(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        status_code: int,
        code: str,
        message: str,
    ) -> None:
        response = build_error_response(
            status_code=status_code,
            code=code,
            message=message,
            request_id=get_request_id(),
        )
        await response(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        maximum_bytes = (
            self.max_upload_request_body_bytes
            if self._is_upload_request(scope)
            else self.max_request_body_bytes
        )

        try:
            content_length = self._content_length(scope.get("headers", []))
        except ValueError:
            await self._reject(
                scope,
                receive,
                send,
                status_code=400,
                code="invalid_content_length",
                message="The request contains an invalid Content-Length header.",
            )
            return

        if content_length is not None and content_length > maximum_bytes:
            await self._reject(
                scope,
                receive,
                send,
                status_code=413,
                code="payload_too_large",
                message="Request Entity Too Large",
            )
            return

        received_bytes = 0

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > maximum_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail="The request body exceeds the configured maximum size.",
                    )
            return message

        await self.app(scope, limited_receive, send)
