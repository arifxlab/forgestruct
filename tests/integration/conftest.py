import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from backend.app.core.config import get_settings
from pydantic import ValidationError
from scripts.backend_test_ownership import IsolationError, verify_test_run_ownership
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Stop before any test runs unless every service belongs to this test run."""

    integration_directory = Path(__file__).parent
    if config.option.collectonly or not any(
        integration_directory in item.path.parents for item in items
    ):
        return
    try:
        asyncio.run(verify_test_run_ownership())
    except (IsolationError, ValidationError) as error:
        reason = str(error) if isinstance(error, IsolationError) else "The settings are invalid."
        pytest.exit(
            f"Integration tests refused to start. {reason} "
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
