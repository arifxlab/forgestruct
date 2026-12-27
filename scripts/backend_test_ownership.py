"""Prove that integration tests use services that belong to the current test run.

Whoever starts the disposable services writes a random token into them from inside their own
containers and gives the same token to pytest. Names, ports, and credentials can match an
unrelated server by accident; the token cannot.
"""

import os
from collections.abc import Iterable

from backend.app.core.config import get_settings
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

TOKEN_VARIABLE = "FORGESTRUCT_TEST_RUN_TOKEN"
DATABASE_URL_VARIABLES = (
    "TEST_DATABASE_URL",
    "FORGESTRUCT_DISPOSABLE_DATABASE_URL",
    "MIGRATION_TEST_ADMIN_URL",
)
REDIS_URL_VARIABLES = ("TEST_REDIS_URL", "TEST_CELERY_BROKER_URL", "TEST_CELERY_RESULT_BACKEND")

# A role comment is visible from every database of the server, and dumps of a database omit it.
DATABASE_TOKEN_QUERY = (
    "SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname = current_user"
)
REDIS_TOKEN_DATABASE = 15
REDIS_TOKEN_KEY = "forgestruct:test-run-token"


class IsolationError(RuntimeError):
    """Raised when services are not proven to belong to the current test run."""


def _variables(names: Iterable[str]) -> set[str]:
    return {os.environ[name] for name in names if os.environ.get(name)}


async def _database_token(url: URL) -> object:
    engine = create_async_engine(url, poolclass=NullPool, connect_args={"timeout": 10})
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(DATABASE_TOKEN_QUERY))
    finally:
        await engine.dispose()


async def _redis_token(url: URL) -> object:
    client = Redis(
        host=url.host or "localhost",
        port=url.port or 6379,
        username=url.username,
        password=url.password,
        db=REDIS_TOKEN_DATABASE,
        decode_responses=True,
        socket_timeout=10,
        socket_connect_timeout=10,
    )
    try:
        return await client.get(REDIS_TOKEN_KEY)
    finally:
        await client.aclose()


async def verify_test_run_ownership() -> None:
    """Read the token from every service the tests can use, without changing anything."""

    token = os.environ.get(TOKEN_VARIABLE)
    if not token:
        raise IsolationError(f"{TOKEN_VARIABLE} is not set.")

    settings = get_settings()
    database_urls = {settings.database_url.get_secret_value()} | _variables(DATABASE_URL_VARIABLES)
    redis_urls = {
        settings.redis_url.get_secret_value(),
        settings.celery_broker_url.get_secret_value(),
        settings.celery_result_backend.get_secret_value(),
    } | _variables(REDIS_URL_VARIABLES)

    for read_token, urls in ((_database_token, database_urls), (_redis_token, redis_urls)):
        for value in sorted(urls):
            address = "a configured service"
            try:
                url = make_url(value)
                address = f"{url.host}:{url.port}/{url.database}"
                found = await read_token(url)
            except (OSError, SQLAlchemyError, RedisError) as error:
                raise IsolationError(
                    f"Could not verify {address}: {type(error).__name__}."
                ) from error
            if found != token:
                raise IsolationError(f"{address} does not belong to this test run.")
