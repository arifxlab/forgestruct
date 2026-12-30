"""One request limit for the whole API, shared by all API processes through Redis."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from heapq import heappop, heappush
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
local count = redis.call('INCRBY', KEYS[1], ARGV[2])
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


@dataclass(slots=True)
class _Window:
    ends_at: float
    count: int = 0
    # Requests that Redis does not know about yet.
    unshared: int = 0


class LocalWindowCounter:
    """Count in this process while Redis is unavailable, in a bounded amount of memory.

    A window is never dropped before it ends. When there is no room, a new identity is refused,
    because admitting it without a count would leave it without a limit.
    """

    def __init__(self, *, max_keys: int = 10_000, clock: Callable[[], float]) -> None:
        self._windows: dict[str, _Window] = {}
        # One entry for each window. A window that was extended is found and queued again.
        self._endings: list[tuple[float, str]] = []
        self._max_keys = max_keys
        self._clock = clock
        # Until then, an identity without a window may be one whose count did not fit.
        self._incomplete_until = 0.0

    def __len__(self) -> int:
        return len(self._windows)

    def _drop_ended(self, now: float) -> None:
        while self._endings and self._endings[0][0] <= now:
            _, key = heappop(self._endings)
            window = self._windows[key]
            if window.ends_at <= now:
                del self._windows[key]
            else:
                heappush(self._endings, (window.ends_at, key))

    def _open(self, key: str, ends_at: float) -> _Window | None:
        if len(self._windows) >= self._max_keys:
            return None
        window = self._windows[key] = _Window(ends_at)
        heappush(self._endings, (ends_at, key))
        return window

    def hit(self, key: str) -> tuple[int, float] | None:
        """Return the count in the current window and the seconds until the window ends.

        Return None if the identity is not counted yet and cannot be counted safely.
        """

        now = self._clock()
        self._drop_ended(now)
        window = self._windows.get(key)
        if window is None:
            if now < self._incomplete_until:
                return None
            window = self._open(key, now + WINDOW_SECONDS)
            if window is None:
                return None
        window.count += 1
        window.unshared += 1
        return window.count, window.ends_at - now

    def seconds_until_room(self) -> float:
        """Return when a refused identity can be counted at the earliest."""

        now = self._clock()
        until = self._incomplete_until
        if len(self._windows) >= self._max_keys:
            until = max(until, self._endings[0][0])
        return max(0.0, until - now)

    def adopt(self, key: str, count: int, remaining: float) -> None:
        """Remember a shared count, so that losing Redis does not reset it."""

        now = self._clock()
        self._drop_ended(now)
        ends_at = now + remaining
        window = self._windows.get(key) or self._open(key, ends_at)
        if window is None:
            self._incomplete_until = max(self._incomplete_until, ends_at)
            return
        is_same_window = abs(window.ends_at - ends_at) < 1
        # Answers for one window can arrive out of order.
        window.count = max(window.count, count) if is_same_window else count
        window.ends_at = max(window.ends_at, ends_at)

    def take_unshared(self, key: str) -> int:
        """Return the requests that Redis does not know about, and count them as shared."""

        self._drop_ended(self._clock())
        window = self._windows.get(key)
        if window is None:
            return 0
        unshared, window.unshared = window.unshared, 0
        return unshared

    def return_unshared(self, key: str, unshared: int) -> None:
        window = self._windows.get(key)
        if window is not None:
            window.unshared += unshared


class ApiRateLimiter:
    """Count requests in fixed windows of one minute.

    A client can use the end of one window and the start of the next, so up to twice the limit
    may pass within a minute.

    If Redis fails, each process counts alone, against its share of every limit: the limit divided
    by `process_count`. It starts from its share of the last count it got from Redis. So
    all processes together admit at most the limit in a window that starts during the outage, and
    at most the limit once more in the window in which the outage starts. This holds only if
    `process_count` is not lower than the real number of processes. It is not a shared limit: a
    client whose requests all reach one process gets only the share of that process.
    """

    def __init__(
        self,
        redis: Redis,
        limits: Mapping[RequestClass, int],
        *,
        process_count: int = 1,
        max_local_keys: int = 10_000,
        redis_timeout_seconds: float = 0.5,
        redis_retry_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if process_count > min(limits.values()):
            raise ValueError("Every request limit must allow each API process one request.")
        self._redis = redis
        self._limits = dict(limits)
        self._process_count = process_count
        self._redis_timeout_seconds = redis_timeout_seconds
        self._redis_retry_seconds = redis_retry_seconds
        self._clock = clock
        # Separate, so that a flood of anonymous sources leaves room for signed-in users.
        self._local = {
            request_class: LocalWindowCounter(max_keys=max_local_keys, clock=clock)
            for request_class in limits
        }
        self._full_logged_until = dict.fromkeys(limits, 0.0)
        self._redis_blocked_until = 0.0
        self._degraded = False

    async def _hit_shared(
        self, request_class: RequestClass, key: str
    ) -> tuple[int, int, float] | None:
        """Return the shared count before and after this request and the seconds left, or None."""

        if self._clock() < self._redis_blocked_until:
            return None
        local = self._local[request_class]
        unshared = local.take_unshared(key)
        try:
            async with asyncio.timeout(self._redis_timeout_seconds):
                count, remaining_ms = await cast(
                    Awaitable[Any],
                    self._redis.eval(
                        _HIT_SCRIPT,
                        1,
                        f"{_KEY_PREFIX}:{request_class.value}:{key}",
                        str(WINDOW_SECONDS * 1000),
                        str(1 + unshared),
                    ),
                )
        except BaseException as error:
            # Redis may have counted them before it failed. Then they count twice, not never.
            local.return_unshared(key, unshared)
            if not isinstance(error, Exception):
                raise
            self._redis_blocked_until = self._clock() + self._redis_retry_seconds
            if not self._degraded:
                self._degraded = True
                logger.error(
                    "Shared request limits are unavailable; each process now counts alone",
                    extra={"event": "api_rate_limit_degraded", **describe_exception(error)},
                )
            return None
        if self._degraded:
            self._degraded = False
            logger.info(
                "Shared request limits are available again",
                extra={"event": "api_rate_limit_restored"},
            )
        count, remaining = int(count), int(remaining_ms) / 1000
        local.adopt(key, ceil(count / self._process_count), remaining)
        return count - 1 - unshared, count, remaining

    def _refuse_uncounted(self, request_class: RequestClass) -> int:
        wait = max(1, ceil(self._local[request_class].seconds_until_room()))
        now = self._clock()
        if now >= self._full_logged_until[request_class]:
            self._full_logged_until[request_class] = now + WINDOW_SECONDS
            log_security_event("rate_limit_capacity_exhausted", outcome=request_class.value)
        return wait

    async def retry_after(
        self, identity: RequestIdentity, request_class: RequestClass
    ) -> int | None:
        """Count a request. Return None if it may proceed, or the seconds to wait."""

        limit = self._limits[request_class]
        shared = await self._hit_shared(request_class, identity.key)
        if shared is not None:
            previous, count, remaining = shared
        else:
            limit //= self._process_count
            counted = self._local[request_class].hit(identity.key)
            if counted is None:
                return self._refuse_uncounted(request_class)
            count, remaining = counted
            previous = count - 1
        if count <= limit:
            return None
        if previous <= limit:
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
