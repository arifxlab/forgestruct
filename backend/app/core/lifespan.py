from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from backend.app.core.redis import close_redis_connection
from backend.app.db.session import dispose_database_engine
from fastapi import FastAPI


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[dict[str, Any]]:
    """Manage shared infrastructure resources across application lifetime."""

    try:
        yield {}
    finally:
        try:
            await close_redis_connection()
        finally:
            await dispose_database_engine()
