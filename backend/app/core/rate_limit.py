"""One request limit for the whole API, shared by all API processes through Redis."""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv6Address, ip_address
from math import ceil
from typing import Any, cast
from uuid import UUID

from redis.asyncio import Redis
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.core.auth import decode_access_token
from backend.app.core.error_responses import build_error_response
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.core.request_context import get_request_id, set_log_context
from backend.app.core.request_paths import is_liveness_request, is_upload_request
from backend.app.core.security_events import log_security_event

logger = get_logger(__name__)

WINDOW_SECONDS = 60
_KEY_PREFIX = "forgestruct:api-rate"
# The count and its expiry change together, so a crash cannot leave a count that never expires.
_HIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
local remaining = redis.call('PTTL', KEYS[1])
if remaining < 0 then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
  remaining = tonumber(ARGV[1])
end
return {count, remaining}
"""


class RequestClass(StrEnum):
    READ = "read"
    WRITE = "write"
    UPLOAD = "upload"
    ANONYMOUS = "anonymous"


@dataclass(frozen=True, slots=True)
class RequestIdentity:
    """The signed-in user, or the source address of a request without a valid token."""

    key: str
    user_id: UUID | None = None


def _source_key(host: str) -> str:
    """Group an IPv6 network, because one client usually controls a whole /64."""

    try:
        address = ip_address(host)
    except ValueError:
        return host
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return f"{IPv6Address(int(address) >> 64 << 64)}/64"
    return str(address)


def identify_request(scope: Scope) -> RequestIdentity:
    """Name who a request counts against, without a database query.

    The token signature is verified, so nobody can use up another user's limit. Whether the
    account is still active is decided later, by the authentication of the route.
    """

    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        user_id = decode_access_token(token.strip())
        if user_id is not None:
            return RequestIdentity(f"user:{user_id}", user_id)
    client = scope.get("client")
    return RequestIdentity(f"source:{_source_key(client[0]) if client else 'unknown'}")


def classify_request(scope: Scope, identity: RequestIdentity) -> RequestClass:
    if identity.user_id is None:
        return RequestClass.ANONYMOUS
    if is_upload_request(scope):
        return RequestClass.UPLOAD
    if scope.get("method") in {"GET", "HEAD", "OPTIONS"}:
        return RequestClass.READ
    return RequestClass.WRITE


class LocalWindowCounter:
    """Count in this process while Redis is unavailable, in a bounded amount of memory."""

    def __init__(self, *, max_keys: int = 10_000, clock: Callable[[], float]) -> None:
        self._windows: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._max_keys = max_keys
        self._clock = clock

    def hit(self, key: str) -> tuple[int, float]:
        """Return the count in the current window and the seconds until the window ends."""

        now = self._clock()
        ends_at, count = self._windows.get(key, (0.0, 0))
        if ends_at <= now:
            self._windows.pop(key, None)
            ends_at, count = now + WINDOW_SECONDS, 0
            if len(self._windows) >= self._max_keys:
                # Insertion order is the order in which the windows end.
                self._windows.popitem(last=False)
        self._windows[key] = (ends_at, count + 1)
        return count + 1, ends_at - now


class ApiRateLimiter:
    """Count requests in fixed windows of one minute.

    A client can use the end of one window and the start of the next, so up to twice the limit
    may pass within a minute. If Redis fails, each process enforces the same limits alone: that
    neither opens the API to a flood nor turns a Redis outage into an API outage.
    """

    def __init__(
        self,
        redis: Redis,
        limits: Mapping[RequestClass, int],
        *,
        redis_timeout_seconds: float = 0.5,
        redis_retry_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis
        self._limits = dict(limits)
        self._redis_timeout_seconds = redis_timeout_seconds
        self._redis_retry_seconds = redis_retry_seconds
        self._clock = clock
        self._local = LocalWindowCounter(clock=clock)
        self._redis_blocked_until = 0.0
        self._degraded = False

    async def _hit(self, key: str) -> tuple[int, float]:
        if self._clock() < self._redis_blocked_until:
            return self._local.hit(key)
        try:
            async with asyncio.timeout(self._redis_timeout_seconds):
                count, remaining_ms = await cast(
                    Awaitable[Any],
                    self._redis.eval(
                        _HIT_SCRIPT, 1, f"{_KEY_PREFIX}:{key}", str(WINDOW_SECONDS * 1000)
                    ),
                )
        except Exception as error:
            self._redis_blocked_until = self._clock() + self._redis_retry_seconds
            if not self._degraded:
                self._degraded = True
                logger.error(
                    "Shared request limits are unavailable; each process now counts alone",
                    extra={"event": "api_rate_limit_degraded", **describe_exception(error)},
                )
            return self._local.hit(key)
        if self._degraded:
            self._degraded = False
            logger.info(
                "Shared request limits are available again",
                extra={"event": "api_rate_limit_restored"},
            )
        return int(count), int(remaining_ms) / 1000

    async def retry_after(
        self, identity: RequestIdentity, request_class: RequestClass
    ) -> int | None:
        """Count a request. Return None if it may proceed, or the seconds to wait."""

        limit = self._limits[request_class]
        count, remaining = await self._hit(f"{request_class.value}:{identity.key}")
        if count <= limit:
            return None
        if count == limit + 1:
            # Once in each window, so that a flood cannot also flood the log.
            log_security_event("request_throttled", outcome=request_class.value)
        return max(1, ceil(remaining))


class ApiRateLimitMiddleware:
    """Refuse a request over its limit before its body is read or a query is made."""

    def __init__(self, app: ASGIApp, *, limiter: ApiRateLimiter) -> None:
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or is_liveness_request(scope):
            await self.app(scope, receive, send)
            return

        identity = identify_request(scope)
        if identity.user_id is not None:
            set_log_context(actor_user_id=str(identity.user_id))
        retry_after = await self.limiter.retry_after(identity, classify_request(scope, identity))
        if retry_after is None:
            await self.app(scope, receive, send)
            return
        response = build_error_response(
            status_code=429,
            code="rate_limit_exceeded",
            message="Too many requests. Wait before you try again.",
            request_id=get_request_id(),
            additional_headers={"Retry-After": str(retry_after)},
        )
        await response(scope, receive, send)
