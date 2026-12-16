import asyncio
import os
import stat
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_platform_operator
from backend.app.core.config import get_settings
from backend.app.core.logging import get_logger
from backend.app.core.redis import redis_client
from backend.app.db.session import AsyncSessionFactory, engine
from backend.app.models.enums import FileRegistrationStatus, ProcessingOperationStatus, WorkerType
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.user import User
from backend.app.schemas.errors import ErrorResponse
from backend.app.services.processing_worker_registry import (
    WorkerRegistryError,
    worker_processes_health,
)

router = APIRouter(tags=["Health"])
logger = get_logger(__name__)
METRICS_WINDOW_DAYS = 30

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

    settings = get_settings()
    timeout = settings.health_check_timeout_seconds
    services = {"database": "available", "redis": "available", "storage": "available"}

    try:
        await asyncio.wait_for(_check_database(), timeout=timeout)
    except (SQLAlchemyError, TimeoutError, OSError) as error:
        services["database"] = "unavailable"
        _log_dependency_failure("database", error)

    try:
        await asyncio.wait_for(redis_client.ping(), timeout=timeout)
    except (RedisError, TimeoutError, OSError) as error:
        services["redis"] = "unavailable"
        _log_dependency_failure("redis", error)

    try:
        await asyncio.wait_for(asyncio.to_thread(_check_storage, settings), timeout=timeout)
    except (OSError, TimeoutError) as error:
        services["storage"] = "unavailable"
        _log_dependency_failure("storage", error)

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


@router.get(
    "/workers",
    responses={
        **INTERNAL_ERROR_RESPONSE,
        503: {
            "model": ErrorResponse,
            "description": "One or more worker types have no live worker.",
        },
    },
)
async def worker_health_check() -> dict[str, object]:
    """Report database-backed worker availability separately from API readiness."""

    settings = get_settings()

    async def collect() -> dict[str, Any]:
        async with AsyncSessionFactory() as session:
            return await worker_processes_health(
                session,
                stale_after_seconds=settings.worker_stale_after_seconds,
            )

    try:
        diagnostics = await asyncio.wait_for(
            collect(),
            timeout=settings.health_check_timeout_seconds,
        )
    except (SQLAlchemyError, WorkerRegistryError, TimeoutError, OSError) as error:
        _log_dependency_failure("workers", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unavailable", "workers": "unavailable"},
        ) from None

    workers: dict[str, dict[str, int | str]] = {}
    for worker_type in WorkerType:
        worker_counts = diagnostics["by_type"][worker_type.value]
        active_count = int(worker_counts["active_worker_count"])
        workers[worker_type.value] = {
            "status": "available" if active_count > 0 else "unavailable",
            "active_worker_count": active_count,
            "stale_worker_count": int(worker_counts["stale_worker_count"]),
        }

    if any(worker["status"] == "unavailable" for worker in workers.values()):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unavailable", "workers": workers},
        )

    return {"status": "available", "workers": workers}


def _log_dependency_failure(dependency: str, error: Exception) -> None:
    logger.error(
        "Readiness dependency unavailable",
        extra={
            "event": "readiness_dependency_unavailable",
            "error_code": f"health_{dependency}_unavailable",
            "exception_type": type(error).__name__,
        },
    )


async def _check_database() -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


def _check_storage(settings: Any) -> None:
    if settings.storage_backend != "local":
        raise OSError("Configured permanent storage backend is unavailable.")
    paths = (settings.storage_local_path, settings.staging_local_path)
    for configured_path in paths:
        path = Path(configured_path).expanduser()
        try:
            path_stat = path.lstat()
        except OSError as error:
            raise OSError("Configured storage directory is unavailable.") from error
        if not stat.S_ISDIR(path_stat.st_mode) or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise OSError("Configured storage directory is unavailable.")


def _duration_metrics(rows: tuple[float | None, int]) -> dict[str, float | int | None]:
    average_seconds, sample_count = rows
    return {
        "sample_count": int(sample_count),
        "average_seconds": round(float(average_seconds), 3)
        if average_seconds is not None
        else None,
    }


async def _operation_metrics(
    session: AsyncSession,
    model: Any,
    statuses: type[FileRegistrationStatus] | type[ProcessingOperationStatus],
) -> dict[str, Any]:
    window_start = func.clock_timestamp() - timedelta(days=METRICS_WINDOW_DAYS)
    within_window = model.created_at >= window_start
    status_rows = await session.execute(
        select(model.status, func.count()).where(within_window).group_by(model.status)
    )
    by_status = {
        str(getattr(operation_status, "value", operation_status)): int(cast(int, count))
        for operation_status, count in status_rows
    }

    retry_count = await session.scalar(
        select(
            func.coalesce(
                func.sum(case((model.attempt_count > 1, model.attempt_count - 1), else_=0)), 0
            )
        ).where(within_window)
    )
    pending_age = await session.scalar(
        select(
            func.extract(
                "epoch",
                func.clock_timestamp() - func.min(model.created_at),
            )
        ).where(within_window, model.status.in_([statuses.PENDING, statuses.RETRY_WAIT]))
    )
    duration = await session.execute(
        select(
            func.avg(
                func.extract(
                    "epoch",
                    model.last_attempt_finished_at - model.last_attempt_started_at,
                )
            ),
            func.count(),
        ).where(
            within_window,
            model.last_attempt_started_at.is_not(None),
            model.last_attempt_finished_at.is_not(None),
        )
    )
    average_seconds_raw, sample_count_raw = duration.one()
    average_seconds = cast(float | None, average_seconds_raw)
    sample_count = cast(int, sample_count_raw)
    return {
        "by_status": by_status,
        "retry_count": int(retry_count or 0),
        "oldest_pending_age_seconds": round(float(pending_age), 3)
        if pending_age is not None
        else None,
        "last_attempt_duration": _duration_metrics((average_seconds, sample_count)),
    }


@router.get("/metrics")
async def metrics_snapshot(
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> dict[str, Any]:
    """Return rolling-window aggregate diagnostics to platform operators."""

    settings = get_settings()

    async def collect() -> dict[str, Any]:
        async with AsyncSessionFactory() as session:
            registrations = await _operation_metrics(
                session, FileRegistrationOperation, FileRegistrationStatus
            )
            processing = await _operation_metrics(
                session, ProcessingOperation, ProcessingOperationStatus
            )
            expired_leases = await session.scalar(
                select(func.count())
                .select_from(ProcessingOperation)
                .where(
                    ProcessingOperation.created_at
                    >= func.clock_timestamp() - timedelta(days=METRICS_WINDOW_DAYS),
                    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                    ProcessingOperation.lease_expires_at <= func.clock_timestamp(),
                )
            )
            workers = await worker_processes_health(
                session,
                stale_after_seconds=settings.worker_stale_after_seconds,
            )
        return {
            "window_days": METRICS_WINDOW_DAYS,
            "registration_operations": registrations,
            "processing_operations": processing,
            "expired_processing_leases": int(expired_leases or 0),
            "worker_processes": workers,
        }

    try:
        return await asyncio.wait_for(
            collect(),
            timeout=settings.health_check_timeout_seconds,
        )
    except (SQLAlchemyError, TimeoutError, OSError) as error:
        logger.error(
            "Operational metrics query failed",
            extra={
                "event": "metrics_query_failed",
                "error_code": "operational_metrics_unavailable",
                "exception_type": type(error).__name__,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operational metrics are temporarily unavailable.",
        ) from None
