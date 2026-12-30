"""The API request limit with a real Redis server."""

import asyncio
import os
from collections.abc import AsyncGenerator, Coroutine
from contextlib import suppress
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.rate_limit import ApiRateLimiter, RequestClass, RequestIdentity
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


async def test_a_real_outage_and_recovery_with_three_instances(redis: Redis, link: _Link) -> None:
    identity = RequestIdentity(f"user:{uuid4()}", uuid4())
    clients: list[Redis] = [from_url(link.url, decode_responses=True) for _ in range(3)]
    instances = [
        _limiter(client, 30, process_count=3, redis_retry_seconds=0.2) for client in clients
    ]

    async def admitted(requests: int) -> int:
        results = await asyncio.gather(
            *(
                instances[index % 3].retry_after(identity, RequestClass.WRITE)
                for index in range(requests)
            )
        )
        return results.count(None)

    try:
        assert await admitted(9) == 9

        await link.cut()
        # Each instance continues from its share of the last count it saw, between 1 and 3 of 10.
        during_outage = await admitted(300)
        assert 21 <= during_outage <= 27
        assert await admitted(300) == 0

        await link.restore()
        await asyncio.sleep(0.3)
        assert await admitted(30) == 0
        shared = await redis.get(f"forgestruct:api-rate:write:{identity.key}")
        assert int(shared) == 9 + 300 + 300 + 30
    finally:
        for client in clients:
            await client.aclose()


async def test_processes_share_one_limit_even_when_requests_race(redis: Redis) -> None:
    identity = RequestIdentity(f"user:{uuid4()}", uuid4())
    processes = [_limiter(redis, 20) for _ in range(3)]

    results = await asyncio.gather(
        *(processes[index % 3].retry_after(identity, RequestClass.WRITE) for index in range(60))
    )

    assert results.count(None) == 20
    assert all(1 <= wait <= 60 for wait in results if wait is not None)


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
