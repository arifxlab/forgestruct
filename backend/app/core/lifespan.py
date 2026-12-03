from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.core.redis import close_redis_connection
from backend.app.db.session import dispose_database_engine

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, Any]]:
    """Manage application-wide infrastructure and logging lifecycle."""

    settings = get_settings()
    configure_logging(settings.app_log_level)

    logger.info(
        "Application startup initiated",
        extra={
            "app_name": settings.app_name,
            "environment": settings.app_env,
        },
    )

    try:
        yield {}
    finally:
        try:
            logger.info("Closing Redis connections")
            await close_redis_connection()
        finally:
            try:
                logger.info("Disposing database engine")
                await dispose_database_engine()
            finally:
                logger.info("Application shutdown completed")
