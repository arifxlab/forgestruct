"""Limit how many transfers use temporary storage at once, in total and for each user."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import status
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.core.error_responses import build_error_response
from backend.app.core.rate_limit import identify_request
from backend.app.core.request_context import get_request_id
from backend.app.core.request_paths import is_download_request

RETRY_AFTER_SECONDS = 30


class TransferSlotsBusyError(RuntimeError):
    """Raised when no slot became free in time."""


class TransferSlots:
    """Slots of this process. No user can hold all of them while another one waits."""

    def __init__(
        self, limit: int, *, per_user_limit: int | None = None, wait_seconds: float = 15
    ) -> None:
        self._limit = limit
        self._per_user_limit = min(per_user_limit or limit, limit)
        self._wait_seconds = wait_seconds
        self._held: Counter[str] = Counter()
        self._changed = asyncio.Condition()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def in_use(self) -> int:
        return self._held.total()

    def _has_slot(self, user: str) -> bool:
        return self._held.total() < self._limit and self._held[user] < self._per_user_limit

    @asynccontextmanager
    async def hold(self, user: str = "") -> AsyncIterator[None]:
        """Hold one slot, waiting briefly for a busy one before giving up."""

        try:
            async with asyncio.timeout(self._wait_seconds), self._changed:
                await self._changed.wait_for(lambda: self._has_slot(user))
                self._held[user] += 1
        except TimeoutError:
            raise TransferSlotsBusyError from None
        try:
            yield
        finally:
            # No await before the count changes, so a cancelled request cannot keep its slot.
            self._held[user] -= 1
            if not self._held[user]:
                del self._held[user]
            await asyncio.shield(self._announce())

    async def _announce(self) -> None:
        async with self._changed:
            self._changed.notify_all()


class DownloadAdmissionMiddleware:
    """Hold a slot until a download is sent and its temporary copy is deleted."""

    def __init__(self, app: ASGIApp, *, slots: TransferSlots) -> None:
        self.app = app
        self.slots = slots

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_download_request(scope):
            await self.app(scope, receive, send)
            return
        identity = identify_request(scope)
        if identity.user_id is None:
            # Without a valid token the route answers 401 and copies nothing.
            await self.app(scope, receive, send)
            return
        try:
            async with self.slots.hold(identity.key):
                await self.app(scope, receive, send)
        except TransferSlotsBusyError:
            response = build_error_response(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="too_many_transfers",
                message="Too many downloads are in progress.",
                request_id=get_request_id(),
                additional_headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
            )
            await response(scope, receive, send)
