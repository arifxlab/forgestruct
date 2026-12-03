from typing import Any

from fastapi import APIRouter, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.redis import redis_client
from backend.app.db.session import engine
from backend.app.schemas.errors import ErrorResponse

router = APIRouter(tags=["Health"])

ResponseMetadata = dict[int | str, dict[str, Any]]

INTERNAL_ERROR_RESPONSE: ResponseMetadata = {
    500: {
        "model": ErrorResponse,
        "description": "An unexpected internal server error.",
    },
}


@router.get(
    "/live",
    responses=INTERNAL_ERROR_RESPONSE,
)
async def liveness_check() -> dict[str, str]:
    """Confirm that the API process is running."""

    return {"status": "alive"}


@router.get(
    "/ready",
    responses={
        **INTERNAL_ERROR_RESPONSE,
        503: {
            "model": ErrorResponse,
            "description": "One or more required dependencies are unavailable.",
        },
    },
)
async def readiness_check() -> dict[str, object]:
    """Verify that required infrastructure dependencies are reachable."""

    services = {
        "database": "available",
        "redis": "available",
    }

    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        services["database"] = "unavailable"

    try:
        await redis_client.ping()
    except RedisError:
        services["redis"] = "unavailable"

    if "unavailable" in services.values():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "not_ready",
                "services": services,
            },
        )

    return {
        "status": "ready",
        "services": services,
    }
