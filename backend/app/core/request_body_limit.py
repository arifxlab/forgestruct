"""Bound the size, and the slowness, of every request body."""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.core.error_responses import build_error_response
from backend.app.core.request_context import get_request_id
from backend.app.core.request_paths import is_upload_request


@dataclass(frozen=True, slots=True)
class BodyPace:
    """How slowly a client may send a body. Only time spent waiting for the client counts."""

    idle_timeout_seconds: float
    grace_seconds: float
    min_bytes_per_second: int

    def allows(self, received_bytes: int, waited_seconds: float) -> bool:
        return (
            waited_seconds <= self.grace_seconds
            or received_bytes >= waited_seconds * self.min_bytes_per_second
        )


def _body_too_slow() -> HTTPException:
    return HTTPException(
        status_code=408,
        detail="The request body arrived too slowly.",
        headers={"Connection": "close"},
    )


class RequestBodyLimitMiddleware:
    """Bound request bodies before FastAPI parses JSON or multipart uploads."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_request_body_bytes: int,
        max_upload_size_bytes: int,
        pace: BodyPace | None = None,
    ) -> None:
        self.app = app
        self.max_request_body_bytes = max_request_body_bytes
        self.max_upload_request_body_bytes = max_upload_size_bytes + max_request_body_bytes
        self.pace = pace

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
            if is_upload_request(scope)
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
        waited_seconds = 0.0
        body_complete = False

        async def receive_in_time() -> Message:
            nonlocal waited_seconds
            # After the body, receive() waits for the client to disconnect, however long.
            if self.pace is None or body_complete:
                return await receive()
            started_at = time.monotonic()
            try:
                async with asyncio.timeout(self.pace.idle_timeout_seconds):
                    message = await receive()
            except TimeoutError:
                raise _body_too_slow() from None
            waited_seconds += time.monotonic() - started_at
            return message

        async def limited_receive() -> Message:
            nonlocal received_bytes, body_complete
            message = await receive_in_time()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > maximum_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail="The request body exceeds the configured maximum size.",
                    )
                body_complete = not message.get("more_body", False)
                if (
                    self.pace is not None
                    and not body_complete
                    and not self.pace.allows(received_bytes, waited_seconds)
                ):
                    raise _body_too_slow()
            return message

        await self.app(scope, limited_receive, send)
