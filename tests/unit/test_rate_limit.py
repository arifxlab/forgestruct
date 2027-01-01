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
    _BEAT_SCRIPT,
    _ECHO_SCRIPT,
    _HIT_SCRIPT,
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
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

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
    """One Redis with a clock of its own. The data stays when a process is cut off."""

    def __init__(self) -> None:
        self.clock = _Clock(1_800_000_000.0)
        self.windows: dict[str, tuple[float, int]] = {}
        self.beats: dict[str, str] = {}
        self.echoes: dict[str, dict[str, str]] = {}

    def execute(self, script: str, keys: int, *arguments: str) -> Any:
        now = self.clock.now
        if script == _BEAT_SCRIPT:
            _, _, echoes_key, process_id, beat, _ = arguments
            self.beats[process_id] = beat
            return [round(now * 1000), _flat(self.beats), _flat(self.echoes.get(echoes_key, {}))]
        if script == _ECHO_SCRIPT:
            process_id = arguments[keys]
            for key, beat in zip(arguments[:keys], arguments[keys + 2 :], strict=True):
                self.echoes.setdefault(key, {})[process_id] = beat
            return 1
        assert script == _HIT_SCRIPT
        key, window_ms = arguments
        window = int(window_ms) / 1000
        ends_at, count = self.windows.get(key, (0.0, 0))
        if ends_at <= now:
            ends_at, count = now + window, 0
        ends_at = min(ends_at, now + window)
        self.windows[key] = (ends_at, count + 1)
        return [count + 1, round((ends_at - now) * 1000), round(now * 1000)]


def _flat(values: dict[str, str]) -> list[str]:
    return [item for pair in values.items() for item in pair]


class _Connection:
    def __init__(self, redis: _SharedRedis) -> None:
        self.redis = redis
        self.is_up = True
        self.can_count = True
        # Set to a list to keep echoes for later, as a paused Redis does.
        self.delayed: list[tuple[Any, ...]] | None = None

    async def eval(self, script: str, keys: int, *arguments: str) -> Any:
        await asyncio.sleep(0)
        if not self.is_up:
            raise ConnectionError("redis is down")
        if script == _ECHO_SCRIPT and self.delayed is not None:
            self.delayed.append((script, keys, *arguments))
            raise TimeoutError
        if script == _HIT_SCRIPT and not self.can_count:
            raise ConnectionError("out of memory")
        return self.redis.execute(script, keys, *arguments)


class _Fleet:
    """Several API processes with one limit of 20.

    Redis and every process have separate clocks with different times. They advance together, but
    a test can change each one alone.
    """

    def __init__(self, processes: int = 2, limit: int = 20) -> None:
        self.limit = limit
        self.elapsed = 0.0
        self.redis = _SharedRedis()
        self.links = [_Connection(self.redis) for _ in range(processes)]
        self.clocks = [_Clock(1000.0 * (index + 1)) for index in range(processes)]
        self.paused: set[int] = set()
        self.limiters = [self._start(index) for index in range(processes)]

    def _start(self, index: int) -> ApiRateLimiter:
        return _limiter(
            self.links[index],
            self.clocks[index],
            self.limit,
            process_count=len(self.links),
            sleep=self.sleep,
        )

    def replace(self, index: int) -> None:
        """Start a new process on another machine after the old one has died."""

        self.links[index] = _Connection(self.redis)
        self.clocks[index] = _Clock(7.0)
        self.limiters[index] = self._start(index)

    def advance(self, seconds: float) -> None:
        self.elapsed += seconds
        self.redis.clock.now += seconds
        for index, clock in enumerate(self.clocks):
            if index not in self.paused:
                clock.now += seconds

    async def sleep(self, seconds: float) -> None:
        wake_at = self.elapsed + seconds
        await asyncio.sleep(0)
        if wake_at > self.elapsed:
            self.advance(wake_at - self.elapsed)

    async def beat(self) -> None:
        for index, limiter in enumerate(self.limiters):
            if len(self.links) > 1 and index not in self.paused:
                with suppress(ConnectionError, TimeoutError):
                    await limiter._renew_lease()

    async def wait(self, seconds: float) -> None:
        """Let time pass while every process renews its lease twice a second."""

        end = self.elapsed + seconds
        while self.elapsed < end - 1e-6:
            self.advance(min(0.5, end - self.elapsed))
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
    fleet.advance(61)
    assert await _admitted(fleet.limiters, 400) == 20
    # One instance alone enforces only its share.
    fleet.advance(61)
    assert await fleet.admitted(0, 400) == 5


async def test_an_outage_does_not_reset_an_identity_that_used_up_its_limit() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    assert await _admitted(fleet.limiters, 100) == 20

    fleet.set_redis(False)
    assert await _admitted(fleet.limiters, 100) == 0
    fleet.advance(61)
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
        fleet.advance(6)
    fleet.set_redis(True)

    assert await fleet.admitted(0, 100) == 14
    fleet.advance(61)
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
    promised_for = fleet.limiters[1]._lease_ends_at - fleet.clocks[1].now
    started = fleet.elapsed
    assert await fleet.admitted(1, 100) == 10
    assert fleet.elapsed - started >= promised_for - 0.001 > 3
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
    fleet.replace(1)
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
    await fleet.limiters[0]._renew_lease()
    assert await fleet.admitted(0, 100) == 10


async def test_a_short_interruption_does_not_split_the_limit() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)

    async def sleep(seconds: float) -> None:
        await fleet.sleep(seconds)
        fleet.set_redis(True)

    fleet.limiters[0]._sleep = sleep
    assert await fleet.admitted(0, 100) == 20
    assert await fleet.admitted(1, 100) == 0


async def test_a_renewed_lease_ends_the_pause_after_a_failure() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)
    assert await fleet.admitted(0, 100) == 10
    fleet.advance(59)
    # This refused request finds Redis still unavailable, so it starts a new pause.
    assert await fleet.admitted(0, 1) == 0
    fleet.set_redis(True)
    await fleet.wait(1)

    started = fleet.elapsed
    assert await fleet.admitted(0, 100) == 20
    assert fleet.elapsed == started


async def test_a_redis_that_renews_leases_but_cannot_count_does_not_block_requests() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.links[1].can_count = False

    async def sleep(seconds: float) -> None:
        await fleet.sleep(seconds)
        await fleet.beat()

    fleet.limiters[1]._sleep = sleep
    started = fleet.elapsed
    assert await fleet.admitted(1, 100) == 10
    assert fleet.elapsed - started <= 2 * 4 + 0.5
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
    end = fleet.elapsed + 50

    while fleet.elapsed < end:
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


@pytest.mark.parametrize("step", [-3600, -61, -5, 5, 61, 3600])
async def test_a_changed_redis_clock_does_not_break_the_limit(step: float) -> None:
    """One process is cut off while the clock of Redis is wrong. Only that clock is changed."""

    fleet = _Fleet()
    await fleet.wait(61)
    fleet.redis.clock.now += step
    fleet.set_redis(False, [1])
    # Longer than the lease on the clock of the process that is cut off.
    await fleet.wait(5)

    for _ in range(5):
        assert await fleet.admitted(1, 100) == 10
        assert await fleet.admitted(0, 100) == 10
        await fleet.wait(61)

    fleet.set_redis(True)
    await fleet.wait(130)
    assert await fleet.admitted(0, 100) == 20


async def test_a_request_right_after_the_lease_respects_the_limit_with_a_late_redis_clock() -> None:
    """The first process gets its requests at the same moment as the one that counts alone."""

    fleet = _Fleet()
    await fleet.wait(61)
    fleet.redis.clock.now -= 600
    fleet.set_redis(False, [1])

    # This waits for the end of the lease. The first process renews nothing meanwhile.
    assert await fleet.admitted(1, 100) == 10
    assert await fleet.admitted(0, 100) == 10


async def test_a_redis_clock_that_is_set_back_does_not_extend_the_window() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    assert await fleet.admitted(0, 100) == 20
    fleet.redis.clock.now -= 3600

    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) == 60
    await fleet.wait(61)
    assert await fleet.admitted(0, 100) == 20


@pytest.mark.parametrize("processes", [1, 2])
async def test_a_redis_clock_that_jumps_ahead_does_not_renew_the_limit(
    processes: int, caplog: pytest.LogCaptureFixture
) -> None:
    """Redis drops its counts, but each process still enforces its share."""

    fleet = _Fleet(processes)
    await fleet.wait(61)
    assert await fleet.admitted(0, 100) == 20
    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            fleet.redis.clock.now += 3600
            assert await _admitted(fleet.limiters[:1], 100) == 0
    events = [getattr(record, "event", None) for record in caplog.records]
    assert events.count("api_rate_limit_clock_changed") == 5

    await fleet.wait(130)
    assert await fleet.admitted(0, 100) == 20


async def test_a_paused_process_does_not_rely_on_promises_that_are_over() -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    fleet.paused = {0}
    fleet.set_redis(False, [1])
    assert await fleet.admitted(1, 100) == 10
    fleet.paused = set()

    # On its own clock, no time has passed since the last promise.
    assert fleet.clocks[0].now < fleet.limiters[0]._others_leased_until
    assert await fleet.admitted(0, 100) == 10


async def test_a_slow_correction_of_the_redis_clock_changes_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fleet = _Fleet()
    await fleet.wait(61)
    with caplog.at_level(logging.INFO):
        for _ in range(60):
            # 0.05 percent, as fast as NTP corrects a clock.
            fleet.redis.clock.now += 0.03
            await fleet.wait(60)
    assert not caplog.records
    assert await fleet.admitted(0, 100) == 20


async def test_a_replacement_waits_for_the_promise_of_the_process_that_it_replaces() -> None:
    """The predecessor dies right after a promise, and its replacement never reaches Redis."""

    fleet = _Fleet()
    await fleet.wait(61)
    fleet.replace(1)
    fleet.set_redis(False, [1])
    started = fleet.elapsed
    first, second = fleet.limiters

    # The other process still relies on the promise, so it may use the whole limit.
    assert await first.retry_after(_USER, RequestClass.READ) is None
    local_only = asyncio.create_task(second.retry_after(_USER, RequestClass.READ))
    while not local_only.done():
        promise_is_trusted = fleet.clocks[0].now < first._others_leased_until
        await asyncio.sleep(0)
        assert not (local_only.done() and promise_is_trusted)
    assert await local_only is None
    assert fleet.elapsed - started >= 4

    # From its first request alone, both enforce only their share, in this and later windows.
    assert await fleet.admitted(1, 100) == 9
    assert await fleet.admitted(0, 100) == 9
    for _ in range(3):
        await fleet.wait(61)
        assert await fleet.admitted(1, 100) == 10
        assert await fleet.admitted(0, 100) == 10


async def test_a_replacement_during_shared_counting_adds_at_most_its_share() -> None:
    """The documented window in which the split mode starts."""

    fleet = _Fleet()
    await fleet.wait(61)
    assert await fleet.admitted(0, 100) == 20
    fleet.replace(1)
    fleet.set_redis(False, [1])

    assert await fleet.admitted(1, 100) == 10
    assert await fleet.admitted(0, 100) == 0


@pytest.mark.parametrize("redis_returns", [True, False])
async def test_a_restart_forgets_what_the_process_counted_alone(redis_returns: bool) -> None:
    """The documented exception: one more share for each restart, also if Redis is back."""

    fleet = _Fleet()
    await fleet.wait(61)
    fleet.set_redis(False)
    assert await _admitted(fleet.limiters, 100) == 20

    fleet.replace(1)
    fleet.set_redis(redis_returns)
    assert await _admitted(fleet.limiters, 100) == 10
    assert await _admitted(fleet.limiters, 100) == 0


@pytest.mark.parametrize("seed", range(300))
async def test_random_clock_changes_and_pauses_never_add_more_than_one_limit(seed: int) -> None:
    """From shared counting on, within one window: the limit, and once more for the split."""

    choose = random.Random(seed)
    fleet = _Fleet()
    await fleet.wait(61)
    total = 0
    end = fleet.elapsed + 45
    while fleet.elapsed < end:
        fleet.set_redis(choose.random() < 0.6, [choose.randrange(2)])
        if choose.random() < 0.4:
            fleet.redis.clock.now += choose.choice([-600, -61, -4, -0.9, 0.9, 4, 61, 600])
        fleet.paused = {choose.randrange(2)} if choose.random() < 0.3 else set()
        running = [index for index in range(2) if index not in fleet.paused]
        admitted = [fleet.admitted(index, choose.randrange(25)) for index in running]
        total += sum(await asyncio.gather(*admitted))
        await fleet.wait(choose.choice([0, 1, 4, 6]) + choose.random())
        assert total <= 40

    # Later windows get the limit once, whoever can reach Redis.
    fleet.paused = set()
    fleet.set_redis(False, [1])
    await fleet.wait(61)
    fleet.redis.clock.now -= 600
    assert await fleet.admitted(1, 100) + await fleet.admitted(0, 100) <= 20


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
    fleet.advance(20.5)
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) == 40

    fleet.set_redis(True)
    fleet.advance(6)
    # The shared window started only now, but the share is free again when the old window ends.
    assert await fleet.limiters[0].retry_after(_USER, RequestClass.READ) == 34
    fleet.advance(34)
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
