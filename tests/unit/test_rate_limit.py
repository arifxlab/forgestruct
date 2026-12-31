import asyncio
import json
import logging
import random
from collections.abc import Sequence
from contextlib import suppress
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import create_access_token
from backend.app.core.logging import JsonFormatter, RequestContextFilter
from backend.app.core.rate_limit import (
    _LEASE_SCRIPT,
    ApiRateLimiter,
    ApiRateLimitMiddleware,
    LocalWindowCounter,
    RequestClass,
    RequestIdentity,
    classify_request,
    identify_request,
)
from backend.app.core.request_context import RequestContextMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient

_USER = RequestIdentity("user:1", UUID(int=1))


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        wake_at = self.now + seconds
        await asyncio.sleep(0)
        self.now = max(self.now, wake_at)


def _limiter(redis: Any, clock: _Clock, limit: int = 2, **options: Any) -> ApiRateLimiter:
    options.setdefault("sleep", clock.sleep)
    return ApiRateLimiter(redis, dict.fromkeys(RequestClass, limit), clock=clock, **options)


class _SharedRedis:
    """One Redis with its own clock. Each process can be cut off, and the data stays."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.windows: dict[str, tuple[float, int]] = {}
        self.leases: dict[str, float] = {}

    def now_ms(self) -> int:
        return round((self.clock.now + 5_000_000) * 1000)

    def execute(self, script: str, *arguments: str) -> list[int]:
        if script == _LEASE_SCRIPT:
            _, process_id, ends_at_ms = arguments
            self.leases[process_id] = int(ends_at_ms)
            return [1]
        key, _, window_ms = arguments
        ends_at, count = self.windows.get(key, (0.0, 0))
        if ends_at <= self.clock.now:
            ends_at, count = self.clock.now + int(window_ms) / 1000, 0
        self.windows[key] = (ends_at, count + 1)
        live = sum(ends_at_ms > self.now_ms() for ends_at_ms in self.leases.values())
        return [count + 1, round((ends_at - self.clock.now) * 1000), live]


class _Connection:
    def __init__(self, redis: _SharedRedis) -> None:
        self.redis = redis
        self.is_up = True
        self.can_count = True
        # Set to a list to keep lease commands for later, as a paused Redis does.
        self.delayed: list[tuple[str, ...]] | None = None

    async def _reach(self) -> None:
        await asyncio.sleep(0)
        if not self.is_up:
            raise ConnectionError("redis is down")

    async def time(self) -> tuple[int, int]:
        await self._reach()
        return divmod(self.redis.now_ms() * 1000, 1_000_000)

    async def eval(self, script: str, _keys: int, *arguments: str) -> list[int]:
        await self._reach()
        if script == _LEASE_SCRIPT and self.delayed is not None:
            self.delayed.append((script, *arguments))
            raise TimeoutError
        if script != _LEASE_SCRIPT and not self.can_count:
            raise ConnectionError("out of memory")
        return self.redis.execute(script, *arguments)


class _Fleet:
    """Several API processes with one limit of 20."""

    def __init__(self, processes: int = 2, limit: int = 20) -> None:
        self.clock = _Clock()
        self.redis = _SharedRedis(self.clock)
        self.links = [_Connection(self.redis) for _ in range(processes)]
        self.limiters = [
            _limiter(link, self.clock, limit, process_count=processes) for link in self.links
        ]

    async def beat(self) -> None:
        for limiter in self.limiters:
            with suppress(ConnectionError, TimeoutError):
                await limiter._renew_lease()

    async def wait(self, seconds: float) -> None:
        """Let time pass while every process renews its lease each second."""

        end = self.clock.now + seconds
        while self.clock.now < end:
            self.clock.now = min(end, self.clock.now + 1)
            await self.beat()

    def set_redis(self, is_up: bool, processes: Sequence[int] | None = None) -> None:
        for index in range(len(self.links)) if processes is None else processes:
            self.links[index].is_up = is_up

    async def admitted(
        self, process: int, requests: int, identity: RequestIdentity | None = None
    ) -> int:
        return await _admitted([self.limiters[process]], requests, identity or _USER)


async def _admitted(
    limiters: list[ApiRateLimiter], requests: int, identity: RequestIdentity = _USER
) -> int:
    """Send concurrent requests to the limiters in turn and return how many may proceed."""

    results = await asyncio.gather(
        *(
            limiters[index % len(limiters)].retry_after(identity, RequestClass.READ)
            for index in range(requests)
        )
    )
    return results.count(None)


def _broken_redis() -> AsyncMock:
    redis = AsyncMock()
    redis.eval.side_effect = ConnectionError("redis is down")
    return redis


def _scope(
    method: str = "GET",
    path: str = "/workspaces",
    *,
    token: str | None = None,
    client: str = "192.0.2.1",
) -> dict[str, Any]:
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    return {
        "type": "http",
        "method": method,
        "path": path,
        "root_path": "",
        "headers": headers,
        "client": (client, 1),
    }


def test_a_valid_token_names_the_user_and_a_forged_one_names_the_source() -> None:
    user_id = uuid4()

    assert identify_request(_scope(token=create_access_token(user_id))).user_id == user_id
    forged = identify_request(_scope(token=create_access_token(user_id) + "x"))
    assert (forged.user_id, forged.key) == (None, "source:192.0.2.1")


@pytest.mark.parametrize(
    ("first", "second", "is_same"),
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True),
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        ("::ffff:192.0.2.1", "192.0.2.1", True),
        ("192.0.2.1", "192.0.2.2", False),
    ],
)
def test_sources_are_grouped_by_ipv6_network(first: str, second: str, is_same: bool) -> None:
    keys = [identify_request(_scope(client=client)).key for client in (first, second)]

    assert (keys[0] == keys[1]) is is_same


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/workspaces", RequestClass.READ),
        ("DELETE", "/files/1", RequestClass.WRITE),
        ("POST", "/projects/1/files", RequestClass.UPLOAD),
        ("GET", "/projects/1/files", RequestClass.READ),
    ],
)
def test_requests_are_classified(method: str, path: str, expected: RequestClass) -> None:
    assert classify_request(_scope(method, path), _USER) is expected
    assert classify_request(_scope(method, path), RequestIdentity("source:x")) is (
        RequestClass.ANONYMOUS
    )


async def test_limits_still_apply_when_redis_is_down() -> None:
    clock = _Clock()
    redis = _broken_redis()
    limiter = _limiter(redis, clock)

    results = [await limiter.retry_after(_USER, RequestClass.READ) for _ in range(3)]
    other = await limiter.retry_after(RequestIdentity("user:2", UUID(int=2)), RequestClass.READ)

    assert results == [None, None, 60]
    assert other is None
    # The other requests did not wait for Redis again.
    assert redis.eval.await_count == 1
    clock.now += 61
    assert await limiter.retry_after(_USER, RequestClass.READ) is None


async def test_redis_is_used_again_after_it_recovers(caplog: pytest.LogCaptureFixture) -> None:
    clock = _Clock()
    redis = _broken_redis()
    limiter = _limiter(redis, clock)
    with caplog.at_level(logging.INFO):
        await limiter.retry_after(_USER, RequestClass.READ)
        redis.eval.side_effect = None
        redis.eval.return_value = [3, 1500, 0]
        clock.now += 6

        assert await limiter.retry_after(_USER, RequestClass.READ) == 2

    events = [getattr(record, "event", None) for record in caplog.records]
    assert events == ["api_rate_limit_degraded", "api_rate_limit_restored", "request_throttled"]


def test_a_full_counter_keeps_live_identities_and_refuses_new_ones() -> None:
    clock = _Clock()
    counter = LocalWindowCounter(max_keys=2, clock=clock)
    assert counter.hit("victim") == (1, 60)
    clock.now += 10
    assert counter.hit("second") == (1, 60)

    assert [counter.hit(f"flood-{index}") for index in range(100)] == [None] * 100
    assert counter.hit("victim") == (2, 50)
    assert len(counter) == len(counter._endings) == 2
    assert counter.seconds_until_room() == 50

    clock.now += 50
    assert counter.hit("new") == (1, 60)
    assert counter.hit("second") == (2, 10)
    assert counter.hit("victim") is None


def test_a_shared_count_that_did_not_fit_is_not_forgotten() -> None:
    clock = _Clock()
    counter = LocalWindowCounter(max_keys=1, clock=clock)
    counter.adopt("first", 1, 5)
    counter.adopt("busy", 100, 30)

    clock.now += 6
    # There is room again, but "busy" would start at one although it has used up its limit.
    assert counter.hit("busy") is None
    assert counter.seconds_until_room() == 24
    clock.now += 24
    assert counter.hit("busy") == (1, 60)


def test_an_extended_window_is_kept_until_its_new_end() -> None:
    clock = _Clock()
    counter = LocalWindowCounter(max_keys=5, clock=clock)
    counter.hit("user")
    clock.now += 50
    counter.adopt("user", 7, 60)

    clock.now += 20
    assert counter.hit("user") == (8, 40)
    clock.now += 40
    assert counter.hit("user") == (1, 60)
    assert len(counter) == len(counter._endings) == 1


async def test_exhausted_capacity_refuses_and_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    limiter = _limiter(_broken_redis(), _Clock(), max_local_keys=2)
    sources = [RequestIdentity(f"source:{index}") for index in range(20)]

    with caplog.at_level(logging.WARNING):
        results = [await limiter.retry_after(item, RequestClass.ANONYMOUS) for item in sources]

    assert results == [None, None] + [60] * 18
    # Anonymous sources do not use up the room of signed-in users.
    assert await limiter.retry_after(_USER, RequestClass.READ) is None
    events = [getattr(record, "event", None) for record in caplog.records]
    assert events.count("rate_limit_capacity_exhausted") == 1


async def test_instances_together_stay_within_the_limit_during_an_outage() -> None:
    fleet = _Fleet(4, limit=21)
    fleet.set_redis(False)

    assert await _admitted(fleet.limiters, 400) == 20
    fleet.clock.now += 61
    assert await _admitted(fleet.limiters, 400) == 20
    # One instance alone enforces only its share.
    fleet.clock.now += 61
    assert await fleet.admitted(0, 400) == 5


async def test_an_outage_does_not_reset_an_identity_that_used_up_its_limit() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    assert await _admitted(fleet.limiters, 100) == 20

    fleet.set_redis(False)
    assert await _admitted(fleet.limiters, 100) == 0
    fleet.clock.now += 61
    assert await _admitted(fleet.limiters, 100) == 20


async def test_requests_admitted_during_an_outage_still_count_after_it() -> None:
    fleet = _Fleet()
    fleet.set_redis(False)
    assert await _admitted(fleet.limiters, 12) == 12

    fleet.set_redis(True)
    await fleet.wait(6)
    assert await _admitted(fleet.limiters, 100) == 8


async def test_a_single_process_keeps_its_local_count_after_an_outage() -> None:
    fleet = _Fleet(1)
    fleet.set_redis(False)
    for _ in range(3):
        assert await fleet.admitted(0, 2) == 2
        fleet.clock.now += 6
    fleet.set_redis(True)

    assert await fleet.admitted(0, 100) == 14
    fleet.clock.now += 61
    assert await fleet.admitted(0, 100) == 20


@pytest.mark.parametrize("knows_redis", [True, False], ids=["running", "just started"])
@pytest.mark.parametrize(
    ("by_first", "by_second"), [(10, 10), (0, 10), (10, 0), (1, 9), (3, 50), (50, 50)]
)
async def test_requests_of_a_silent_process_count_after_an_outage(
    by_first: int, by_second: int, knows_redis: bool
) -> None:
    """After the outage, every request reaches the first process. The second one gets none."""

    fleet = _Fleet()
    if knows_redis:
        await fleet.wait(61)
    fleet.set_redis(False)
    outage = [await fleet.admitted(0, by_first), await fleet.admitted(1, by_second)]
    assert outage == [min(by_first, 10), min(by_second, 10)]

    fleet.set_redis(True)
    after = 0
    for _ in range(9):
        await fleet.wait(6)
        after += await fleet.admitted(0, 100)
    assert after == 10 - outage[0]
    assert sum(outage) + after <= 20

    # Once those windows have ended, one process may admit the whole limit again.
    await fleet.wait(130)
    assert await fleet.admitted(0, 100) == 20


async def test_a_process_that_never_noticed_the_outage_of_another_one_respects_it() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False, [1])

    # The first request waits until the others must know that this process counts alone.
    lease_ends_at = fleet.limiters[1]._lease_ends_at
    assert await fleet.admitted(1, 100) == 10
    assert fleet.clock.now >= lease_ends_at > 0
    assert await fleet.admitted(0, 100) == 10

    fleet.set_redis(True)
    await fleet.wait(6)
    assert await _admitted(fleet.limiters, 100) == 0


async def test_a_process_that_does_not_return_leaves_the_others_their_share() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False, [1])
    assert await fleet.admitted(1, 100) == 10

    for _ in range(5):
        assert await fleet.admitted(0, 100) == 10
        await fleet.wait(61)


async def test_a_replaced_process_is_trusted_only_after_a_window() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)
    assert await fleet.admitted(1, 100) == 10
    fleet.limiters[1] = _limiter(fleet.links[1], fleet.clock, 20, process_count=2)
    fleet.set_redis(True)

    await fleet.wait(50)
    assert await fleet.admitted(0, 100) == 10
    await fleet.wait(71)
    assert await fleet.admitted(0, 100) == 20


async def test_a_lease_that_redis_executes_late_does_not_count() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    link = fleet.links[1]
    link.delayed = []
    await fleet.beat()
    fleet.set_redis(False, [1])
    assert await fleet.admitted(1, 100) == 10

    assert link.delayed
    for command in link.delayed:
        fleet.redis.execute(*command)
    assert await fleet.admitted(0, 100) == 10


async def test_a_short_interruption_does_not_split_the_limit() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)

    async def sleep(seconds: float) -> None:
        await fleet.clock.sleep(seconds)
        fleet.set_redis(True)

    fleet.limiters[0]._sleep = sleep
    assert await fleet.admitted(0, 100) == 20
    assert await fleet.admitted(1, 100) == 0


async def test_a_renewed_lease_ends_the_pause_after_a_failure() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)
    assert await fleet.admitted(0, 100) == 10
    fleet.clock.now += 59
    # This refused request finds Redis still unavailable, so it starts a new pause.
    assert await fleet.admitted(0, 1) == 0
    fleet.set_redis(True)
    await fleet.wait(1)

    started = fleet.clock.now
    assert await fleet.admitted(0, 100) == 20
    assert fleet.clock.now == started


async def test_a_redis_that_renews_leases_but_cannot_count_does_not_block_requests() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.links[1].can_count = False

    async def sleep(seconds: float) -> None:
        await fleet.clock.sleep(seconds)
        await fleet.beat()

    fleet.limiters[1]._sleep = sleep
    started = fleet.clock.now
    assert await fleet.admitted(1, 100) == 10
    assert fleet.clock.now - started <= 2 * 3 + 0.5
    assert await fleet.admitted(0, 100) == 10


@pytest.mark.parametrize("seed", range(200))
async def test_random_outages_and_recoveries_never_exceed_the_limit(seed: int) -> None:
    """Every request falls into one window, in which both processes have counted alone."""

    choose = random.Random(seed)
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)
    total = await fleet.admitted(0, 1) + await fleet.admitted(1, 1)
    assert total == 2
    end = fleet.clock.now + 50

    while fleet.clock.now < end:
        fleet.set_redis(choose.random() < 0.6, [choose.randrange(2)])
        requests = [choose.randrange(8), choose.choice([0, choose.randrange(8)])]
        total += sum(
            await asyncio.gather(*(fleet.admitted(index, requests[index]) for index in range(2)))
        )
        await fleet.wait(choose.choice([0, 1, 4, 6]) + choose.random())
        assert total <= 20

    fleet.set_redis(True)
    await fleet.wait(130)
    assert await fleet.admitted(0, 100) == 20


async def test_recovery_keeps_users_sources_and_classes_apart() -> None:
    fleet = _Fleet()
    fleet.set_redis(False)
    source = RequestIdentity("source:192.0.2.1")
    other = RequestIdentity("user:2", UUID(int=2))
    assert await fleet.admitted(1, 100) == 10
    assert await fleet.admitted(1, 100, source) == 10
    fleet.set_redis(True)
    await fleet.wait(6)

    assert await fleet.admitted(0, 100) == 10
    assert await fleet.admitted(0, 100, source) == 10
    # Nobody has used these limits, but the second process may still count alone.
    assert await fleet.admitted(0, 100, other) == 10
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.WRITE) is None


async def test_retry_after_names_the_end_of_the_window_that_refuses() -> None:
    fleet = _Fleet()
    fleet.set_redis(False)
    assert await fleet.admitted(0, 10) == 10
    fleet.clock.now += 20.5
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) == 40

    fleet.set_redis(True)
    fleet.clock.now += 6
    # The shared window started only now, but the share is free again when the old window ends.
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) == 34
    fleet.clock.now += 34
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) is None


async def test_the_mode_and_a_failed_lease_are_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fleet = _Fleet()
    rounds = 0

    async def sleep(_seconds: float) -> None:
        nonlocal rounds
        rounds += 1
        if rounds == 5:
            raise asyncio.CancelledError

    with caplog.at_level(logging.INFO):
        await _admitted(fleet.limiters[:1], 3)
        await fleet.wait(61)
        await _admitted(fleet.limiters[:1], 3)
        fleet.set_redis(False)
        fleet.limiters[0]._sleep = sleep
        with pytest.raises(asyncio.CancelledError):
            await fleet.limiters[0].keep_lease()

    events = [getattr(record, "event", None) for record in caplog.records]
    assert events == [
        "api_rate_limit_split",
        "api_rate_limit_shared",
        "api_rate_limit_lease_failed",
    ]


def test_more_processes_than_requests_are_refused() -> None:
    with pytest.raises(ValueError, match="each API process"):
        _limiter(_broken_redis(), _Clock(), 2, process_count=3)


def _limited_app(limit: int) -> FastAPI:
    application = FastAPI()

    @application.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/workspaces")
    async def workspaces() -> list[str]:
        return []

    application.add_middleware(
        ApiRateLimitMiddleware, limiter=_limiter(_broken_redis(), _Clock(), limit)
    )
    application.add_middleware(RequestContextMiddleware)
    return application


def test_a_request_over_the_limit_gets_429_and_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    user_id = uuid4()
    token = create_access_token(user_id)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(_limited_app(1)) as client, caplog.at_level(logging.WARNING):
        for handler in (caplog.handler,):
            handler.addFilter(RequestContextFilter())
        responses = [client.get("/workspaces", headers=headers) for _ in range(4)]
        anonymous = client.get("/workspaces")
        live = [client.get("/health/live").status_code for _ in range(5)]

    assert [response.status_code for response in responses] == [200, 429, 429, 429]
    assert responses[1].headers["retry-after"] == "60"
    assert responses[1].headers["x-request-id"]
    assert responses[1].json()["error"]["code"] == "rate_limit_exceeded"
    assert anonymous.status_code == 200
    assert live == [200] * 5
    throttled = [
        json.loads(JsonFormatter().format(record))
        for record in caplog.records
        if getattr(record, "event", None) == "request_throttled"
    ]
    assert len(throttled) == 1
    assert throttled[0]["actor_user_id"] == str(user_id)
    assert throttled[0]["source_address"] == "testclient"
    assert token not in json.dumps(throttled)
