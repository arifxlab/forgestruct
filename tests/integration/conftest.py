from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool


@pytest.fixture(scope="session", autouse=True)
def require_disposable_database() -> None:
    """Stop before any test when the settings name a developer or deployed database."""

    settings = get_settings()
    url = make_url(settings.database_url.get_secret_value())
    if (
        settings.app_env != "testing"
        or url.username != "forgestruct_test"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
    ):
        pytest.exit(
            "Integration tests need a disposable database. "
            "Run them with: uv run python -m scripts.run_backend_tests",
            returncode=3,
        )


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide a PostgreSQL session isolated by an outer transaction."""

    settings = get_settings()

    test_engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
    )

    try:
        async with test_engine.connect() as connection:
            outer_transaction = await connection.begin()

            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            )

            try:
                yield session
            finally:
                await session.close()
                await outer_transaction.rollback()
    finally:
        await test_engine.dispose()
