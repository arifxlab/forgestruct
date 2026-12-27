"""The production session dependency against PostgreSQL."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
from backend.app.db import session as session_module
from backend.app.models.workspace import Workspace
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

session_scope = asynccontextmanager(session_module.get_db_session)


@pytest_asyncio.fixture
async def engine(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncEngine, None]:
    """Bind the production session factory to a pool with exactly one connection.

    A connection that is not returned makes the next checkout time out.
    """

    engine = create_async_engine(
        get_settings().database_url.get_secret_value(),
        pool_size=1,
        max_overflow=0,
        pool_timeout=5,
    )
    monkeypatch.setitem(session_module.AsyncSessionFactory.kw, "bind", engine)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _add_workspace(session: session_module.AsyncSession, name: str) -> None:
    session.add(Workspace(name=name))
    await session.flush()


async def _assert_released_and_rolled_back(engine: AsyncEngine, name: str) -> None:
    assert engine.pool.checkedout() == 0
    async with session_scope() as session:
        assert await session.scalar(select(Workspace.id).where(Workspace.name == name)) is None
    assert engine.pool.checkedout() == 0


async def test_normal_completion_releases_the_connection_without_committing(
    engine: AsyncEngine,
) -> None:
    name = f"session-{uuid4()}"

    async with session_scope() as session:
        await _add_workspace(session, name)
        assert engine.pool.checkedout() == 1

    await _assert_released_and_rolled_back(engine, name)


async def test_consumer_exception_rolls_back_and_releases_the_connection(
    engine: AsyncEngine,
) -> None:
    name = f"session-{uuid4()}"

    with pytest.raises(RuntimeError, match="consumer failed"):
        async with session_scope() as session:
            await _add_workspace(session, name)
            raise RuntimeError("consumer failed")

    await _assert_released_and_rolled_back(engine, name)


@pytest.mark.parametrize("during_query", [False, True], ids=["between queries", "during a query"])
async def test_cancellation_rolls_back_and_releases_the_connection(
    engine: AsyncEngine, during_query: bool
) -> None:
    name = f"session-{uuid4()}"
    flushed = asyncio.Event()

    async def consume() -> None:
        async with session_scope() as session:
            await _add_workspace(session, name)
            flushed.set()
            if during_query:
                await session.execute(text("SELECT pg_sleep(30)"))
            await asyncio.Event().wait()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(flushed.wait(), timeout=10)
    # Let the consumer reach its next wait, which is the running query or the idle event.
    await asyncio.sleep(0.2)
    assert engine.pool.checkedout() == 1
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=10)

    await _assert_released_and_rolled_back(engine, name)
