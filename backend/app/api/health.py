import asyncio
import os
import stat
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import PlainTextResponse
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
from backend.app.services.registration_staging_recovery import measure_staging_cleanup_backlog
from backend.app.services.registration_storage_cleanup import measure_registration_storage_debt
from backend.app.services.storage_findings import measure_reconciliation_health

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


def _escape_prometheus_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _append_prometheus_metric(
    lines: list[str],
    name: str,
    help_text: str,
    samples: list[tuple[dict[str, str], int | float]],
) -> None:
    lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} gauge"))
    for labels, value in samples:
        label_text = ""
        if labels:
            rendered_labels = ",".join(
                f'{label_name}="{_escape_prometheus_label(label_value)}"'
                for label_name, label_value in sorted(labels.items())
            )
            label_text = f"{{{rendered_labels}}}"
        lines.append(f"{name}{label_text} {value}")


def _prometheus_metrics_text(snapshot: dict[str, Any]) -> str:
    lines: list[str] = []
    _append_prometheus_metric(
        lines,
        "forgestruct_operation_metrics_window_days",
        "Rolling window in days used for operation aggregates.",
        [({}, int(snapshot["window_days"]))],
    )

    operation_status_samples: list[tuple[dict[str, str], int | float]] = []
    retry_samples: list[tuple[dict[str, str], int | float]] = []
    pending_age_samples: list[tuple[dict[str, str], int | float]] = []
    average_duration_samples: list[tuple[dict[str, str], int | float]] = []
    duration_count_samples: list[tuple[dict[str, str], int | float]] = []
    for operation_type in ("registration", "processing"):
        metrics = snapshot[f"{operation_type}_operations"]
        operation_status_samples.extend(
            (
                {"operation_type": operation_type, "status": str(operation_status)},
                int(count),
            )
            for operation_status, count in sorted(metrics["by_status"].items())
        )
        retry_samples.append(({"operation_type": operation_type}, int(metrics["retry_count"])))
        pending_age = metrics["oldest_pending_age_seconds"]
        if pending_age is not None:
            pending_age_samples.append(({"operation_type": operation_type}, float(pending_age)))
        duration = metrics["last_attempt_duration"]
        average_duration = duration["average_seconds"]
        if average_duration is not None:
            average_duration_samples.append(
                ({"operation_type": operation_type}, float(average_duration))
            )
        duration_count_samples.append(
            ({"operation_type": operation_type}, int(duration["sample_count"]))
        )

    _append_prometheus_metric(
        lines,
        "forgestruct_operations_created_30d",
        "Operations created in the trailing 30-day window by type and status.",
        operation_status_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_operation_retry_attempts_30d",
        "Retry attempts in the trailing 30-day window by operation type.",
        retry_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_oldest_pending_operation_age_seconds",
        "Age of the oldest pending or retry-wait operation within the rolling window.",
        pending_age_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_last_attempt_duration_seconds_avg_30d",
        "Average completed last-attempt duration in the rolling window.",
        average_duration_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_last_attempt_duration_samples_30d",
        "Completed last-attempt samples used by the rolling average.",
        duration_count_samples,
    )

    _append_prometheus_metric(
        lines,
        "forgestruct_processing_expired_leases_30d",
        "Expired processing leases created in the trailing 30-day window.",
        [({}, int(snapshot["expired_processing_leases"]))],
    )

    staging_cleanup = snapshot["registration_staging_cleanup"]
    cleanup_age = staging_cleanup["oldest_pending_age_seconds"]
    _append_prometheus_metric(
        lines,
        "forgestruct_registration_staging_cleanup_pending",
        "Completed registrations whose staged copy is not yet confirmed deleted.",
        [({}, int(staging_cleanup["pending_count"]))],
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_registration_staging_cleanup_oldest_age_seconds",
        "Seconds since the oldest registration with a pending staging cleanup finished.",
        [({}, float(cleanup_age))] if cleanup_age is not None else [],
    )

    _append_prometheus_metric(
        lines,
        "forgestruct_discarded_registration_objects_pending",
        "Stored objects of discarded registrations that are not yet confirmed deleted.",
        [({}, int(snapshot["discarded_registration_objects"]))],
    )
    reconciliation = snapshot["storage_reconciliation"]
    run_age = reconciliation["last_run_age_seconds"]
    _append_prometheus_metric(
        lines,
        "forgestruct_storage_reconciliation_last_run_age_seconds",
        "Seconds since the last finished storage reconciliation; absent if it never ran.",
        [({}, float(run_age))] if run_age is not None else [],
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_storage_findings_open",
        "Unresolved storage problems found by reconciliation, by kind.",
        [
            ({"kind": str(kind)}, int(count))
            for kind, count in sorted(reconciliation["open_findings"].items())
        ],
    )

    worker_types = snapshot["worker_processes"]["by_type"]
    active_worker_samples: list[tuple[dict[str, str], int | float]] = []
    stale_worker_samples: list[tuple[dict[str, str], int | float]] = []
    worker_state_samples: list[tuple[dict[str, str], int | float]] = []
    for worker_type, diagnostics in sorted(worker_types.items()):
        labels = {"worker_type": str(worker_type)}
        active_worker_samples.append((labels, int(diagnostics["active_worker_count"])))
        stale_worker_samples.append((labels, int(diagnostics["stale_worker_count"])))
        state_counts = diagnostics["state_counts"]
        worker_state_samples.extend(
            ({**labels, "state": str(worker_state)}, int(count))
            for worker_state, count in sorted(state_counts.items())
        )

    _append_prometheus_metric(
        lines,
        "forgestruct_worker_processes_active",
        "Workers with a fresh ready heartbeat by worker type.",
        active_worker_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_worker_processes_stale",
        "Workers with stale active-state heartbeats by worker type.",
        stale_worker_samples,
    )
    _append_prometheus_metric(
        lines,
        "forgestruct_worker_processes_by_state",
        "Worker process records in the retained diagnostic window by type and state.",
        worker_state_samples,
    )

    return "\n".join(lines) + "\n"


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
            staging_cleanup = await measure_staging_cleanup_backlog(session)
            discarded_objects = await measure_registration_storage_debt(session)
            reconciliation = await measure_reconciliation_health(session)
        return {
            "window_days": METRICS_WINDOW_DAYS,
            "registration_operations": registrations,
            "processing_operations": processing,
            "expired_processing_leases": int(expired_leases or 0),
            "registration_staging_cleanup": {
                "pending_count": staging_cleanup.pending_count,
                "oldest_pending_age_seconds": staging_cleanup.oldest_age_seconds,
            },
            "discarded_registration_objects": discarded_objects,
            "storage_reconciliation": {
                "last_run_age_seconds": reconciliation.last_run_age_seconds,
                "open_findings": reconciliation.open_findings,
            },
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


@router.get("/metrics/prometheus", response_class=PlainTextResponse)
async def prometheus_metrics_snapshot(
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> PlainTextResponse:
    """Expose bounded rolling metrics in Prometheus text exposition format."""

    metrics = await metrics_snapshot(_operator)
    return PlainTextResponse(
        _prometheus_metrics_text(metrics),
        media_type="text/plain; version=0.0.4",
    )
