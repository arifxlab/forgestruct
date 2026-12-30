import json
import logging
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import create_access_token
from backend.app.core.logging import JsonFormatter, RequestContextFilter
from backend.app.core.rate_limit import (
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


def _limiter(redis: Any, clock: _Clock, limit: int = 2) -> ApiRateLimiter:
    return ApiRateLimiter(redis, dict.fromkeys(RequestClass, limit), clock=clock)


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
        redis.eval.return_value = [3, 1500]
        clock.now += 6

        assert await limiter.retry_after(_USER, RequestClass.READ) == 2

    events = [getattr(record, "event", None) for record in caplog.records]
    assert events == ["api_rate_limit_degraded", "api_rate_limit_restored", "request_throttled"]


def test_local_counts_use_bounded_memory() -> None:
    counter = LocalWindowCounter(max_keys=3, clock=_Clock())
    for index in range(10):
        counter.hit(str(index))

    assert len(counter._windows) == 3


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
