"""The API request limit with a real Redis server."""

import asyncio
import os
from collections.abc import AsyncGenerator, Coroutine
from typing import Any, cast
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


def _limiter(redis: Redis, limit: int) -> ApiRateLimiter:
    # A slow test machine must not turn this into a test of the fallback.
    return ApiRateLimiter(redis, dict.fromkeys(RequestClass, limit), redis_timeout_seconds=10)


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
