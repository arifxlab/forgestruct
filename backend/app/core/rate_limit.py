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
from uuid import UUID, uuid4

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
_BEATS_KEY = f"{_KEY_PREFIX}:beats"
_SEEN_KEY = f"{_KEY_PREFIX}:seen"
_ECHOES_KEY = f"{_KEY_PREFIX}:echoes"
# Only for removing what stopped processes leave behind. Nothing relies on it.
_KEEP_MS = 60_000
# Clocks that are slowly corrected, for example by NTP, move apart by less than this.
_MAX_CLOCK_DRIFT = 0.001
# The count and its expiry change together, so a crash cannot leave a count that never expires.
# A count that would last for more than a window was made before the clock of Redis was set back.
_HIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
local remaining = redis.call('PTTL', KEYS[1])
if remaining < 0 or remaining > tonumber(ARGV[1]) then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
  remaining = tonumber(ARGV[1])
end
local time = redis.call('TIME')
return {count, remaining, time[1] * 1000 + math.floor(time[2] / 1000)}
"""
# Publish the beat of this process. Return the beats of all, and who has echoed which beat of ours.
_BEAT_SCRIPT = """
local time = redis.call('TIME')
local now = time[1] * 1000 + math.floor(time[2] / 1000)
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('ZADD', KEYS[2], now, ARGV[1])
for _, range in ipairs({{'-inf', now - ARGV[3]}, {now + ARGV[3], '+inf'}}) do
  for _, gone in ipairs(redis.call('ZRANGEBYSCORE', KEYS[2], range[1], range[2])) do
    redis.call('HDEL', KEYS[1], gone)
    redis.call('ZREM', KEYS[2], gone)
  end
end
return {now, redis.call('HGETALL', KEYS[1]), redis.call('HGETALL', KEYS[3])}
"""
_ECHO_SCRIPT = """
for index, key in ipairs(KEYS) do
  redis.call('HSET', key, ARGV[1], ARGV[index + 2])
  redis.call('PEXPIRE', key, ARGV[2])
end
return 1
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


class LocalWindowCounter:
    """Count the requests of this process, in a bounded amount of memory.

    A window is never dropped before it ends. When there is no room, a new identity is refused,
    because admitting it without a count would leave it without a limit.
    """

    def __init__(
        self,
        *,
        max_keys: int = 10_000,
        window_seconds: float = WINDOW_SECONDS,
        clock: Callable[[], float],
    ) -> None:
        self._windows: dict[str, _Window] = {}
        # One entry for each window. A window that was extended is found and queued again.
        self._endings: list[tuple[float, str]] = []
        self._max_keys = max_keys
        self._window_seconds = window_seconds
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
            window = self._open(key, now + self._window_seconds)
            if window is None:
                return None
        window.count += 1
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


@dataclass(frozen=True, slots=True)
class _SharedHit:
    count: int
    remaining: float
    # Whether every process counts in Redis, so that the shared count is complete.
    is_complete: bool


class ApiRateLimiter:
    """Count requests in fixed windows of one minute.

    A client can use the end of one window and the start of the next, so up to twice the limit
    may pass within a minute.

    There are two modes. In the shared mode, the count in Redis decides. In the split mode, each
    process admits at most its share: the limit divided by `process_count`. All processes together
    then stay within the limit without knowing about each other.

    A count in Redis is complete only if no process counts alone. The shared mode therefore needs
    a promise of every other process that it does not:

    - Each process publishes beats: the time on its own clock. The others echo a beat, and with
      it promise not to count alone for `lease_seconds` from then on. An echo cannot be older than
      its beat, so the process that sent the beat knows from its own clock how long the promise
      lasts at least. The time of Redis is not involved, and an echo that arrives late is an echo
      of an old beat.
    - A process that loses Redis waits until its last promise has ended before it counts alone.
    - It promises again only when every window that it counted alone has ended. It does not need
      to report them, so it does not matter whether it gets another request, is still cut off, or
      has crashed.
    - A new process waits for the promises of the process that it replaces before it counts alone,
      and for one window before it promises anything, because that process may have counted alone.

    Redis ends the windows by its own clock. Each answer contains its time. If that has advanced
    more than the clock of this process, windows may have ended too early, or this process was
    paused and relies on promises that are over. It then uses the split mode for one window.

    So all processes together admit at most the limit in a window of the split mode, and at most
    the limit once more in the window in which the split mode starts. This holds only if
    `process_count` is not lower than the real number of processes, and if no process is replaced
    before the windows that it counted alone have ended. A single process needs no promises.
    """

    def __init__(
        self,
        redis: Redis,
        limits: Mapping[RequestClass, int],
        *,
        process_count: int = 1,
        max_local_keys: int = 10_000,
        window_seconds: float = WINDOW_SECONDS,
        lease_seconds: float = 4.0,
        redis_timeout_seconds: float = 0.5,
        redis_retry_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if process_count > min(limits.values()):
            raise ValueError("Every request limit must allow each API process one request.")
        self._redis = redis
        self._limits = dict(limits)
        self._process_count = process_count
        self._window_seconds = window_seconds
        self._lease_seconds = lease_seconds
        self._redis_timeout_seconds = redis_timeout_seconds
        self._redis_retry_seconds = redis_retry_seconds
        self._clock = clock
        self._sleep = sleep
        # Separate, so that a flood of anonymous sources leaves room for signed-in users.
        self._local = {
            request_class: LocalWindowCounter(
                max_keys=max_local_keys, window_seconds=window_seconds, clock=clock
            )
            for request_class in limits
        }
        self._full_logged_until = dict.fromkeys(limits, 0.0)
        self._redis_blocked_until = 0.0
        self._degraded = False
        self._lease_failed = False
        self._is_split: bool | None = None
        self._process_id = str(uuid4())
        # How far the clocks of Redis and this process may move apart unnoticed. Others rely on a
        # promise for less time than it lasts, and this is less than the difference.
        self._clock_tolerance = lease_seconds / 4
        self._trusted_seconds = lease_seconds * 0.7
        now = clock()
        # Until then, this process has promised not to count alone. A process that it replaces may
        # have promised it just before.
        self._lease_ends_at = now + lease_seconds if process_count > 1 else 0.0
        # Until then, all other processes have promised it too.
        self._others_leased_until = 0.0
        # Until then, a window may be open whose requests Redis does not know.
        self._uncounted_until = now + window_seconds if process_count > 1 else 0.0
        # How far the clock of Redis is ahead of the clock of this process at least, and when that
        # was measured.
        self._clock_offset: tuple[float, float] | None = None

    def _holds_lease(self) -> bool:
        return self._clock() < self._lease_ends_at

    def _count_alone_from(self, now: float) -> None:
        """Rely on the shared counts only when every window that is open now has ended."""

        self._uncounted_until = max(self._uncounted_until, now + self._window_seconds)

    def _is_clock_steady(self, sent_at: float, redis_ms: int) -> bool:
        """Compare how far the clocks of Redis and of this process have advanced."""

        now = self._clock()
        if now - sent_at > self._clock_tolerance / 2:
            # Too slow to tell.
            return False
        # Redis read its clock between `sent_at` and `now`.
        lowest, highest = redis_ms / 1000 - now, redis_ms / 1000 - sent_at
        known, measured_at = self._clock_offset or (lowest, now)
        known += max(0.0, now - measured_at) * _MAX_CLOCK_DRIFT
        is_steady = highest - known <= self._clock_tolerance
        is_set_back = known - highest > self._clock_tolerance
        self._clock_offset = (min(known, lowest) if is_steady else lowest, now)
        if not is_steady:
            self._count_alone_from(now)
        if not is_steady or is_set_back:
            logger.warning(
                "The clock of Redis was changed, or this process was paused",
                extra={"event": "api_rate_limit_clock_changed"},
            )
        return is_steady

    async def _renew_lease(self) -> None:
        async with asyncio.timeout(self._redis_timeout_seconds):
            sent_at = self._clock()
            redis_ms, beats, echoes = await cast(
                Awaitable[Any],
                self._redis.eval(
                    _BEAT_SCRIPT,
                    3,
                    _BEATS_KEY,
                    _SEEN_KEY,
                    f"{_ECHOES_KEY}:{self._process_id}",
                    self._process_id,
                    str(int(sent_at * 1000)),
                    str(_KEEP_MS),
                ),
            )
            self._is_clock_steady(sent_at, int(redis_ms))
            # Redis returns names and values in turn.
            promises = sorted(
                (int(beat) / 1000 + self._trusted_seconds for beat in echoes[1::2]), reverse=True
            )
            others = self._process_count - 1
            self._others_leased_until = promises[others - 1] if len(promises) >= others else 0.0

            to_echo = {
                process_id: beat
                for process_id, beat in zip(beats[::2], beats[1::2], strict=True)
                if process_id != self._process_id
            }
            now = self._clock()
            if now < self._uncounted_until or not to_echo:
                return
            # Set before Redis is asked: others may see the promise although the answer gets lost.
            self._lease_ends_at = now + self._lease_seconds
            await cast(
                Awaitable[Any],
                self._redis.eval(
                    _ECHO_SCRIPT,
                    len(to_echo),
                    *(f"{_ECHOES_KEY}:{process_id}" for process_id in to_echo),
                    self._process_id,
                    str(_KEEP_MS),
                    *to_echo.values(),
                ),
            )
            # Redis answers again, so requests need not wait for the end of an earlier pause.
            self._redis_blocked_until = 0.0

    async def keep_lease(self) -> None:
        """Renew the promise of this process until cancelled, also while there are no requests."""

        while self._process_count > 1:
            try:
                await self._renew_lease()
                self._lease_failed = False
            except Exception as error:
                if not self._lease_failed:
                    self._lease_failed = True
                    logger.error(
                        "This process cannot renew its lease for shared request limits",
                        extra={"event": "api_rate_limit_lease_failed", **describe_exception(error)},
                    )
            await self._sleep(self._lease_seconds / 8)

    async def _hit_shared(self, request_class: RequestClass, key: str) -> _SharedHit | None:
        """Count a request in Redis. Return None if Redis did not answer."""

        if self._clock() < self._redis_blocked_until:
            return None
        sent_at = self._clock()
        try:
            async with asyncio.timeout(self._redis_timeout_seconds):
                count, remaining_ms, redis_ms = await cast(
                    Awaitable[Any],
                    self._redis.eval(
                        _HIT_SCRIPT,
                        1,
                        f"{_KEY_PREFIX}:{request_class.value}:{key}",
                        str(int(self._window_seconds * 1000)),
                    ),
                )
        except Exception as error:
            self._redis_blocked_until = self._clock() + (
                self._lease_seconds / 10 if self._holds_lease() else self._redis_retry_seconds
            )
            if not self._degraded:
                self._degraded = True
                logger.error(
                    "Redis is unavailable for the request limits",
                    extra={"event": "api_rate_limit_degraded", **describe_exception(error)},
                )
            return None
        if self._degraded:
            self._degraded = False
            logger.info(
                "Redis is available again for the request limits",
                extra={"event": "api_rate_limit_restored"},
            )
        is_steady = self._is_clock_steady(sent_at, int(redis_ms))
        now = self._clock()
        is_complete = (
            is_steady
            and now >= self._uncounted_until
            and (self._process_count == 1 or now < self._others_leased_until)
        )
        return _SharedHit(int(count), int(remaining_ms) / 1000, is_complete)

    async def _hit_shared_while_leased(
        self, request_class: RequestClass, key: str
    ) -> _SharedHit | None:
        """Try again until Redis answers or the lease has ended, so that counting alone is safe."""

        give_up_at: float | None = None
        while True:
            shared = await self._hit_shared(request_class, key)
            if shared is not None or not self._holds_lease():
                return shared
            now = self._clock()
            if give_up_at is None:
                give_up_at = self._lease_ends_at
            elif now >= give_up_at:
                # The lease is still renewed although Redis cannot count. Let it end.
                self._count_alone_from(now)
            await self._sleep(min(self._lease_seconds / 10, self._lease_ends_at - now))

    def _log_mode(self, is_split: bool) -> None:
        if self._process_count == 1 or is_split == self._is_split:
            return
        self._is_split = is_split
        if is_split:
            logger.warning(
                "Each process enforces its share of the request limits",
                extra={"event": "api_rate_limit_split"},
            )
        else:
            logger.info(
                "All processes share the request limits", extra={"event": "api_rate_limit_shared"}
            )

    def _refuse_uncounted(self, request_class: RequestClass) -> int:
        wait = max(1, ceil(self._local[request_class].seconds_until_room()))
        now = self._clock()
        if now >= self._full_logged_until[request_class]:
            self._full_logged_until[request_class] = now + self._window_seconds
            log_security_event("rate_limit_capacity_exhausted", outcome=request_class.value)
        return wait

    async def retry_after(
        self, identity: RequestIdentity, request_class: RequestClass
    ) -> int | None:
        """Count a request. Return None if it may proceed, or the seconds to wait."""

        limit = self._limits[request_class]
        local = self._local[request_class]
        shared = await self._hit_shared_while_leased(request_class, identity.key)
        # Nothing below waits, so the lease cannot be renewed before the request is counted.
        is_split = shared is None or not shared.is_complete
        self._log_mode(is_split)

        # Every count that applies, with its limit and the seconds until it ends.
        counts: list[tuple[int, int, float]] = []
        if shared is not None:
            counts.append((shared.count, limit, shared.remaining))
        if is_split:
            own = local.hit(identity.key)
            if own is None:
                return self._refuse_uncounted(request_class)
            counts.append((own[0], limit // self._process_count, own[1]))
        elif shared is not None:
            local.adopt(identity.key, ceil(shared.count / self._process_count), shared.remaining)

        exceeded = [item for item in counts if item[0] > item[1]]
        if not exceeded:
            if shared is None:
                self._count_alone_from(self._clock())
            return None
        if any(count == allowed + 1 for count, allowed, _ in exceeded):
            # Not for every refusal, so that a flood cannot also flood the log.
            log_security_event("request_throttled", outcome=request_class.value)
        return max(1, ceil(max(remaining for _, _, remaining in exceeded)))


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
