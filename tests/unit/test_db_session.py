"""Direct tests of the production session dependency. They need no database."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from backend.app.db import session as session_module
from sqlalchemy.ext.asyncio import AsyncSession

# FastAPI drives a generator dependency through this same wrapper.
session_scope = asynccontextmanager(session_module.get_db_session)


class ConsumerError(Exception):
    """A failure raised by the code that uses the session."""


@pytest.fixture
def closed_sessions(monkeypatch: pytest.MonkeyPatch) -> list[AsyncSession]:
    """Record each session whose real close has finished."""

    closed: list[AsyncSession] = []
    real_close = AsyncSession.close

    async def close(self: AsyncSession) -> None:
        await real_close(self)
        closed.append(self)

    monkeypatch.setattr(AsyncSession, "close", close)
    return closed


@pytest.fixture
def commits(monkeypatch: pytest.MonkeyPatch) -> list[AsyncSession]:
    """Record sessions that were committed."""

    committed: list[AsyncSession] = []

    async def commit(self: AsyncSession) -> None:
        committed.append(self)

    monkeypatch.setattr(AsyncSession, "commit", commit)
    return committed


async def test_session_stays_open_for_the_consumer_and_closes_once(
    closed_sessions: list[AsyncSession], commits: list[AsyncSession]
) -> None:
    async with session_scope() as session:
        assert isinstance(session, AsyncSession)
        assert session.bind is session_module.engine
        await session.begin()
        assert closed_sessions == []

    assert closed_sessions == [session]
    assert not session.in_transaction()
    assert commits == []


async def test_consumer_exception_propagates_after_the_session_closes(
    closed_sessions: list[AsyncSession], commits: list[AsyncSession]
) -> None:
    error = ConsumerError("consumer failed")

    with pytest.raises(ConsumerError) as caught:
        async with session_scope() as session:
            await session.begin()
            raise error

    assert caught.value is error
    assert closed_sessions == [session]
    assert not session.in_transaction()
    assert commits == []


async def test_cancelling_the_consumer_closes_the_session_and_stays_cancelled(
    closed_sessions: list[AsyncSession], commits: list[AsyncSession]
) -> None:
    sessions: list[AsyncSession] = []
    consuming = asyncio.Event()

    async def consume() -> None:
        async with session_scope() as session:
            await session.begin()
            sessions.append(session)
            consuming.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(consume())
    await consuming.wait()
    assert closed_sessions == []
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert task.cancelled()
    assert closed_sessions == sessions
    assert not sessions[0].in_transaction()
    assert commits == []


async def test_each_use_receives_its_own_session(closed_sessions: list[AsyncSession]) -> None:
    async with session_scope() as first, session_scope() as second:
        assert first is not second

    assert closed_sessions == [second, first]
