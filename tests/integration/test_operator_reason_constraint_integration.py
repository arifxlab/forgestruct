"""The database rule that every operator event has a reason, and the migration that installs it.

Each test migrates a database of its own, so that the character classification of its locale is
known: `C` calls no character above ASCII a space, and `en_US.utf8` calls some of them spaces.
"""

import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.config import get_settings
from backend.app.models.processing_operation_event import (
    REASON_WHITESPACE,
    ProcessingOperationEvent,
)
from backend.app.services.processing_operation_events import (
    OperationReasonError,
    normalize_manual_reason,
)
from sqlalchemy import CheckConstraint, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

BEFORE_EVENTS = "a7d3f05b91ce"
EVENTS = "b6e2c94d1f70"
CONSTRAINT = "ck_processing_operation_events_operator_reason_present"


def migrate(sync_connection: Connection, direction: str, revision: str) -> None:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.attributes["connection"] = sync_connection
    getattr(command, direction)(config, revision)


async def run_migration(engine: AsyncEngine, direction: str, revision: str) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(migrate, direction, revision)


@pytest_asyncio.fixture(params=["C", "en_US.utf8"])
async def empty_database(request: pytest.FixtureRequest) -> AsyncGenerator[AsyncEngine, None]:
    url = make_url(get_settings().database_url.get_secret_value())
    name = f"test_operator_reason_{uuid4().hex}"
    server = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    engine = create_async_engine(url.set(database=name), poolclass=NullPool)
    try:
        async with server.connect() as connection:
            await connection.execute(
                text(
                    f"CREATE DATABASE \"{name}\" TEMPLATE template0 ENCODING 'UTF8' "
                    f"LC_COLLATE '{request.param}' LC_CTYPE '{request.param}'"
                )
            )
        yield engine
    finally:
        await engine.dispose()
        async with server.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        await server.dispose()


async def insert_event(
    connection: AsyncConnection, reason: str | None, *, operator: bool = True
) -> None:
    await connection.execute(
        text(
            "INSERT INTO processing_operation_events (id, operation_id, operation_type, "
            "actor_type, actor_user_id, action, previous_status, new_status, "
            "previous_lease_generation, new_lease_generation, attempt_count, reason) VALUES "
            "(gen_random_uuid(), gen_random_uuid(), 'pdf_extraction', :actor, "
            "CASE WHEN :operator THEN gen_random_uuid() END, :action, 'failed', 'retry_wait', "
            "1, 2, 1, :reason)"
        ),
        {
            "actor": "operator" if operator else "system",
            "operator": operator,
            "action": "retry_requested" if operator else "lease_reclaimed",
            "reason": reason,
        },
    )


async def is_accepted(engine: AsyncEngine, reason: str | None, *, operator: bool = True) -> bool:
    """Try one insert against the real constraint and leave nothing behind."""

    async with engine.connect() as connection:
        try:
            await insert_event(connection, reason, operator=operator)
        except IntegrityError as error:
            assert CONSTRAINT in str(error)
            return False
        finally:
            await connection.rollback()
    return True


async def assert_reason_is_enforced(engine: AsyncEngine) -> None:
    for blank in (None, "", *REASON_WHITESPACE, REASON_WHITESPACE):
        assert not await is_accepted(engine, blank), repr(blank)
    for usable in ("x", "\u00a0disk replaced\u3000", "\u78c1\u789f\u5df2\u66f4\u6362", "x" * 500):
        assert await is_accepted(engine, usable), repr(usable)
    # The rule is about people. A worker's event may omit the reason.
    assert await is_accepted(engine, None, operator=False)


async def stored_events(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT * FROM processing_operation_events ORDER BY id")
        )
        return [tuple(row) for row in rows]


async def constraint_is_validated(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        (validated,) = await connection.scalars(
            text("SELECT convalidated FROM pg_constraint WHERE conname = :name"),
            {"name": CONSTRAINT},
        )
    return bool(validated)


def test_blank_characters_are_exactly_those_that_python_calls_whitespace() -> None:
    whitespace = {chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace()}
    assert set(REASON_WHITESPACE) == whitespace
    assert {"\u00a0", "\u1680", "\u2003", "\u2028", "\u202f", "\u205f", "\u3000"} <= whitespace


@pytest.mark.parametrize("blank", [*REASON_WHITESPACE, REASON_WHITESPACE])
def test_service_normalization_treats_the_same_characters_as_blank(blank: str) -> None:
    with pytest.raises(OperationReasonError):
        normalize_manual_reason(blank)
    assert normalize_manual_reason(f"{blank}disk{blank}replaced{blank}") == f"disk{blank}replaced"


@pytest.mark.asyncio
async def test_fresh_database_rejects_every_blank_reason(empty_database: AsyncEngine) -> None:
    await run_migration(empty_database, "upgrade", "head")
    await assert_reason_is_enforced(empty_database)
    assert await constraint_is_validated(empty_database)


@pytest.mark.asyncio
async def test_migration_and_model_define_the_same_constraint(empty_database: AsyncEngine) -> None:
    await run_migration(empty_database, "upgrade", "head")
    (model,) = [
        item
        for item in ProcessingOperationEvent.__table__.constraints  # type: ignore[attr-defined]
        if isinstance(item, CheckConstraint) and str(item.name) == CONSTRAINT
    ]
    definition = "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"
    async with empty_database.begin() as connection:
        migrated = await connection.scalar(text(definition), {"name": CONSTRAINT})
        await connection.exec_driver_sql(
            "CREATE TEMP TABLE from_model (actor_type varchar(8), reason varchar(500), "
            f"CONSTRAINT from_model_check CHECK ({model.sqltext}))"
        )
        assert await connection.scalar(text(definition), {"name": "from_model_check"}) == migrated


@pytest.mark.asyncio
@pytest.mark.parametrize("first_form", [True, False], ids=["no-constraint", "locale-constraint"])
@pytest.mark.parametrize("has_blank", [True, False], ids=["blank-events", "clean-events"])
async def test_upgrade_keeps_every_event_and_installs_the_constraint(
    empty_database: AsyncEngine, first_form: bool, has_blank: bool
) -> None:
    """Revision b6e2c94d1f70 existed in two forms, and either may have recorded blank reasons."""

    await run_migration(empty_database, "upgrade", EVENTS)
    async with empty_database.begin() as connection:
        if first_form:
            await connection.execute(
                text(f"ALTER TABLE processing_operation_events DROP CONSTRAINT {CONSTRAINT}")
            )
        await insert_event(connection, "disk replaced")
        await insert_event(connection, None, operator=False)
        if has_blank:
            # The later form of the constraint already refused some of these, but not U+001C.
            for blank in (None, "", " \t", "\u00a0", "\u3000") if first_form else ("\x1c",):
                await insert_event(connection, blank)
    before = await stored_events(empty_database)

    await run_migration(empty_database, "upgrade", "head")

    assert await stored_events(empty_database) == before
    assert await constraint_is_validated(empty_database) is not has_blank
    await assert_reason_is_enforced(empty_database)
    for statement in (
        "UPDATE processing_operation_events SET reason = 'rewritten'",
        "DELETE FROM processing_operation_events",
        "TRUNCATE processing_operation_events",
    ):
        async with empty_database.connect() as connection:
            with pytest.raises(DBAPIError, match="append-only"):
                await connection.execute(text(statement))

    # Going back one revision removes neither events nor the rule, and can be repeated.
    await run_migration(empty_database, "downgrade", EVENTS)
    assert await stored_events(empty_database) == before
    await assert_reason_is_enforced(empty_database)
    await run_migration(empty_database, "upgrade", "head")
    assert await stored_events(empty_database) == before
    await assert_reason_is_enforced(empty_database)

    with pytest.raises(RuntimeError, match="Refusing to drop"):
        await run_migration(empty_database, "downgrade", BEFORE_EVENTS)
    assert await stored_events(empty_database) == before
