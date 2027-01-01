"""The API request limit with a real Redis server."""

import asyncio
import json
import os
import sys
import time
from collections.abc import AsyncGenerator, Coroutine
from contextlib import suppress
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.rate_limit import (
    _BEATS_KEY,
    _ECHOES_KEY,
    _KEY_PREFIX,
    _SEEN_KEY,
    ApiRateLimiter,
    RequestClass,
    RequestIdentity,
)
from backend.app.core.redis import rate_limit_redis_client
from backend.app.main import app
from fastapi.testclient import TestClient
from redis.asyncio import Redis, from_url


@pytest_asyncio.fixture
async def redis() -> AsyncGenerator[Redis, None]:
    client: Redis = from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
    yield client
    await client.aclose()


def _limiter(redis: Redis, limit: int, **options: Any) -> ApiRateLimiter:
    # A slow test machine must not turn this into a test of the fallback.
    return ApiRateLimiter(
        redis, dict.fromkeys(RequestClass, limit), redis_timeout_seconds=10, **options
    )


async def _shared_limiters(redis: Redis, limit: int, count: int) -> list[ApiRateLimiter]:
    limiters = [_limiter(redis, limit, process_count=count, lease_seconds=30) for _ in range(count)]
    for limiter in limiters:
        # As if the process had already run for one window.
        limiter._uncounted_until = 0
    # Publish, echo, and read the echoes.
    for _ in range(2):
        for limiter in limiters:
            await limiter._renew_lease()
    return limiters


class _Link:
    """A TCP connection to the real Redis that a test can cut and restore."""

    def __init__(self, redis_url: str) -> None:
        self._target = urlsplit(redis_url)
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._pumps: set[asyncio.Task[None]] = set()
        self.port = 0

    @property
    def url(self) -> str:
        credentials, at, _ = self._target.netloc.rpartition("@")
        return self._target._replace(netloc=f"{credentials}{at}127.0.0.1:{self.port}").geturl()

    async def _pump(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(OSError):
            while block := await reader.read(65536):
                writer.write(block)
                await writer.drain()
        writer.close()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        redis_reader, redis_writer = await asyncio.open_connection(
            self._target.hostname, self._target.port
        )
        self._writers |= {writer, redis_writer}
        for pump in (self._pump(reader, redis_writer), self._pump(redis_reader, writer)):
            task = asyncio.create_task(pump)
            self._pumps.add(task)

    async def restore(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def cut(self) -> None:
        if self._server is not None:
            self._server.close()
        for writer in self._writers:
            writer.transport.abort()
        self._writers.clear()
        await asyncio.gather(*self._pumps, return_exceptions=True)
        self._pumps.clear()


@pytest_asyncio.fixture
async def link() -> AsyncGenerator[_Link, None]:
    link = _Link(os.environ["TEST_REDIS_URL"])
    await link.restore()
    yield link
    await link.cut()


_WINDOW_SECONDS = 8
_OPTIONS = {
    "window_seconds": _WINDOW_SECONDS,
    "lease_seconds": 2.0,
    "redis_retry_seconds": 0.2,
}


class _Process:
    """A limiter in an operating-system process of its own."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process

    @classmethod
    async def start(cls, redis_url: str) -> "_Process":
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "tests.integration.rate_limit_process",
            redis_url,
            json.dumps(_OPTIONS),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        started = cls(process)
        assert await started._answer() == "ready"
        return started

    async def _answer(self) -> str:
        assert self._process.stdout is not None
        async with asyncio.timeout(60):
            return (await self._process.stdout.readline()).decode().strip()

    async def admitted(self, requests: int, key: str, request_class: str = "write") -> int:
        assert self._process.stdin is not None
        command = {"requests": requests, "key": key, "class": request_class}
        self._process.stdin.write(json.dumps(command).encode() + b"\n")
        return int(await self._answer())

    async def stop(self) -> None:
        with suppress(ProcessLookupError):
            self._process.kill()
        await self._process.wait()


async def _forget_processes(redis: Redis) -> None:
    await redis.delete(_BEATS_KEY, _SEEN_KEY)


async def _wait_until_shared(redis: Redis) -> None:
    """Wait until both processes echo each other, and have had the time to read it."""

    async with asyncio.timeout(60):
        while True:
            beats = await redis.hgetall(_BEATS_KEY)
            echoes = [await redis.hlen(f"{_ECHOES_KEY}:{process}") for process in beats]
            if echoes == [1, 1]:
                await asyncio.sleep(1)
                return
            await asyncio.sleep(0.05)


@pytest_asyncio.fixture
async def processes(redis: Redis, link: _Link) -> AsyncGenerator[list[_Process], None]:
    await _forget_processes(redis)
    started = [await _Process.start(link.url) for _ in range(2)]
    yield started
    for process in started:
        await process.stop()
    await _forget_processes(redis)


@pytest.mark.parametrize(
    ("by_first", "by_second", "identity_class"),
    [(10, 10, "write"), (0, 10, "write"), (3, 50, "anonymous")],
)
async def test_two_processes_keep_one_limit_when_requests_return_through_one(
    redis: Redis,
    link: _Link,
    processes: list[_Process],
    by_first: int,
    by_second: int,
    identity_class: str,
) -> None:
    first, second = processes
    key = f"test:{uuid4()}"
    await _wait_until_shared(redis)
    await link.cut()
    started = time.monotonic()
    outage = await asyncio.gather(
        first.admitted(by_first, key, identity_class),
        second.admitted(by_second, key, identity_class),
    )
    assert outage == [min(by_first, 10), min(by_second, 10)]

    # The second process gets no request after the outage, and Redis is lost once more.
    after = 0
    for _ in range(2):
        await link.restore()
        await asyncio.sleep(0.5)
        after += await first.admitted(60, key, identity_class)
        await link.cut()
        after += await first.admitted(60, key, identity_class)
    elapsed = time.monotonic() - started
    assert elapsed < _WINDOW_SECONDS, "The machine was too slow to stay within one window."
    assert after == 10 - outage[0]
    assert sum(outage) + after <= 20

    # When those windows have ended, one process may again use the whole limit. The window in Redis
    # began later than the ones of the processes, and also holds the refused requests.
    await link.restore()
    await asyncio.sleep(_WINDOW_SECONDS + 1)
    await _wait_until_shared(redis)
    assert await first.admitted(60, key, identity_class) == 20
    assert await second.admitted(60, key, identity_class) == 0


async def test_processes_share_one_limit_even_when_requests_race(redis: Redis) -> None:
    identity = RequestIdentity(f"user:{uuid4()}", uuid4())
    await _forget_processes(redis)
    processes = await _shared_limiters(redis, 20, 3)

    results = await asyncio.gather(
        *(processes[index % 3].retry_after(identity, RequestClass.WRITE) for index in range(60))
    )

    assert results.count(None) == 20
    assert all(1 <= wait <= 60 for wait in results if wait is not None)
    await _forget_processes(redis)


async def test_an_echo_of_an_old_beat_is_no_promise(redis: Redis) -> None:
    await _forget_processes(redis)
    first, _ = await _shared_limiters(redis, 20, 2)
    identity = RequestIdentity(f"user:{uuid4()}", uuid4())
    echoes_key = f"{_ECHOES_KEY}:{first._process_id}"
    [(other, beat)] = (await redis.hgetall(echoes_key)).items()
    await redis.hset(echoes_key, other, str(int(beat) - 30_000))
    await first._renew_lease()

    results = [await first.retry_after(identity, RequestClass.READ) for _ in range(30)]

    assert results.count(None) == 10
    await _forget_processes(redis)


async def test_a_window_from_before_the_redis_clock_was_set_back_ends_in_time(
    redis: Redis,
) -> None:
    limiter = _limiter(redis, 5)
    identity = RequestIdentity(f"user:{uuid4()}", uuid4())
    await limiter.retry_after(identity, RequestClass.READ)
    key = f"{_KEY_PREFIX}:read:{identity.key}"
    await redis.pexpire(key, 3_600_000)

    await limiter.retry_after(identity, RequestClass.READ)

    assert 0 < await redis.pttl(key) <= 60_000
    assert await redis.get(key) == "2"


@pytest.mark.parametrize("age_seconds", [3600, -3600])
async def test_a_stopped_process_is_forgotten(redis: Redis, age_seconds: int) -> None:
    await _forget_processes(redis)
    seconds, _ = await redis.time()
    await redis.hset(_BEATS_KEY, "stopped", "1")
    await redis.zadd(_SEEN_KEY, {"stopped": (int(seconds) - age_seconds) * 1000})

    limiter = _limiter(redis, 20, process_count=2)
    await limiter._renew_lease()

    assert set(await redis.hgetall(_BEATS_KEY)) == {limiter._process_id}
    assert await redis.zcard(_SEEN_KEY) == 1
    await _forget_processes(redis)


async def test_classes_and_identities_have_separate_limits(redis: Redis) -> None:
    limiter = _limiter(redis, 1)
    first, second = (RequestIdentity(f"user:{uuid4()}", uuid4()) for _ in range(2))

    assert await limiter.retry_after(first, RequestClass.READ) is None
    assert await limiter.retry_after(first, RequestClass.READ) is not None
    assert await limiter.retry_after(first, RequestClass.WRITE) is None
    assert await limiter.retry_after(second, RequestClass.READ) is None


async def test_every_count_expires(redis: Redis) -> None:
    identity = RequestIdentity(f"source:{uuid4()}")
    await _limiter(redis, 5).retry_after(identity, RequestClass.ANONYMOUS)

    assert 0 < await redis.pttl(f"forgestruct:api-rate:anonymous:{identity.key}") <= 60_000


@pytest.mark.parametrize("_run", ["first", "second"])
def test_connections_do_not_outlive_the_event_loop_of_a_test(_run: str) -> None:
    # The first run leaves a connection behind. The second one shuts the application down.
    with TestClient(app):
        pass
    assert asyncio.run(cast(Coroutine[Any, Any, bool], rate_limit_redis_client.ping()))
