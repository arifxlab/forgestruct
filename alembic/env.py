import asyncio
from logging.config import fileConfig
from typing import Any

import backend.app.models.ai_analysis  # noqa: F401
import backend.app.models.csv_extraction  # noqa: F401
import backend.app.models.docx_extraction  # noqa: F401

# Import model modules to register their tables in Base.metadata for Alembic.
import backend.app.models.file_asset  # noqa: F401
import backend.app.models.file_registration_operation  # noqa: F401
import backend.app.models.ingestion_batch  # noqa: F401
import backend.app.models.pdf_extraction  # noqa: F401
import backend.app.models.processing_operation  # noqa: F401
import backend.app.models.processing_operation_event  # noqa: F401
import backend.app.models.processing_worker  # noqa: F401
import backend.app.models.project  # noqa: F401
import backend.app.models.reconstruction  # noqa: F401
import backend.app.models.registration_event  # noqa: F401
import backend.app.models.search_indexes  # noqa: F401
import backend.app.models.security_audit_event  # noqa: F401
import backend.app.models.storage_reconciliation  # noqa: F401
import backend.app.models.storage_write_intent  # noqa: F401
import backend.app.models.user  # noqa: F401
import backend.app.models.workspace  # noqa: F401
import backend.app.models.workspace_membership  # noqa: F401
import backend.app.models.xlsx_extraction  # noqa: F401
from alembic import context
from alembic.runtime.migration import MigrationContext
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from sqlalchemy import Column, pool
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy import String as SQLAlchemyString
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.sql.type_api import TypeEngine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def compare_type(
    context: MigrationContext,
    inspected_column: Column[Any],
    metadata_column: Column[Any],
    inspected_type: TypeEngine[Any],
    metadata_type: TypeEngine[Any],
) -> bool | None:
    if (
        isinstance(inspected_type, SQLAlchemyString)
        and isinstance(metadata_type, SQLAlchemyEnum)
        and not metadata_type.native_enum
        and metadata_type.create_constraint
        and inspected_type.length is not None
        and all(len(value) <= inspected_type.length for value in metadata_type.enums)
    ):
        return False
    return None


def get_database_url() -> str:
    """Return the application database URL without exposing credentials in config files."""
    return get_settings().database_url.get_secret_value()


def run_migrations_offline() -> None:
    """Run migrations without creating a database connection."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=compare_type,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Configure migration context and execute migrations."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=compare_type,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an asynchronous engine and execute migrations."""
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations using an asynchronous database connection."""
    connection = config.attributes.get("connection")
    if connection is not None:
        do_run_migrations(connection)
        return
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
