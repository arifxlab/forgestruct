from redis.asyncio import Redis, from_url

from backend.app.core.config import get_settings

settings = get_settings()

# redis-py's URL factory is currently exposed as untyped to Mypy.
redis_client: Redis = from_url(  # type: ignore[no-untyped-call]
    settings.redis_url.get_secret_value(),
    encoding="utf-8",
    decode_responses=True,
    max_connections=20,
    socket_connect_timeout=5,
    socket_timeout=5,
    health_check_interval=30,
)


# Request limits run before everything else, so they must neither wait for other users of the pool
# nor for the longer timeouts above.
rate_limit_redis_client: Redis = from_url(  # type: ignore[no-untyped-call]
    settings.redis_url.get_secret_value(),
    decode_responses=True,
    max_connections=50,
    socket_connect_timeout=0.5,
    socket_timeout=0.5,
)


async def verify_redis_connection() -> bool:
    """Check Redis connectivity with a lightweight PING."""

    return bool(await redis_client.ping())


async def close_redis_connection() -> None:
    """Close the Redis clients and release pooled connections."""

    try:
        await rate_limit_redis_client.aclose()
    finally:
        await redis_client.aclose()
