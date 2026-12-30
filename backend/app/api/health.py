import asyncio
import os
import stat
import tempfile
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from redis.exceptions import RedisError
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_platform_operator
from backend.app.core.config import Settings, get_settings
from backend.app.core.disk_capacity import measure_volume
from backend.app.core.logging import get_logger
from backend.app.core.redis import redis_client
from backend.app.db.session import AsyncSessionFactory, engine
from backend.app.models.enums import WorkerType
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.user import User
from backend.app.schemas.errors import ErrorResponse
from backend.app.services.operation_backlog_metrics import (
    OperationBacklog,
    measure_operation_backlog,
)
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


def _measure_volumes(settings: Settings) -> dict[str, dict[str, int]]:
    """Measure the volumes that this API process writes to, leaving out an unreadable one."""

    volumes = {}
    for name, path, reserve_bytes in (
        ("staging", settings.staging_local_path, settings.storage_min_free_bytes),
        ("storage", settings.storage_local_path, settings.storage_min_free_bytes),
        ("temporary", tempfile.gettempdir(), settings.temporary_min_free_bytes),
    ):
        try:
            space = measure_volume(path)
        except OSError as error:
            _log_dependency_failure(f"{name}_volume", error)
            continue
        volumes[name] = {**asdict(space), "reserve_bytes": reserve_bytes}
    return volumes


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
    backlog: OperationBacklog,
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
        "oldest_pending_age_seconds": backlog.oldest_pending_age_seconds,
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


# One gauge per queue. Ages are absent when no operation is in that state.
_BACKLOG_GAUGES = (
    (
        "forgestruct_oldest_pending_operation_age_seconds",
        "Seconds since the oldest pending or retry-wait operation was created.",
        "oldest_pending_age_seconds",
    ),
    (
        "forgestruct_oldest_claimable_operation_age_seconds",
        "Longest time an operation has been ready to claim: pending, or a retry that is due.",
        "oldest_claimable_age_seconds",
    ),
    (
        "forgestruct_operation_retries_due",
        "Operations whose scheduled retry time has passed.",
        "due_retry_count",
    ),
    (
        "forgestruct_oldest_due_retry_age_seconds",
        "Seconds since the oldest due retry became due.",
        "oldest_due_retry_age_seconds",
    ),
    (
        "forgestruct_oldest_active_attempt_age_seconds",
        "Seconds since the oldest unfinished attempt started.",
        "oldest_active_attempt_age_seconds",
    ),
    (
        "forgestruct_operation_expired_leases",
        "Processing operations whose lease expired and was not yet reclaimed.",
        "expired_lease_count",
    ),
    (
        "forgestruct_active_attempts_without_live_worker",
        "Attempts with a valid lease whose worker has no fresh heartbeat. Diagnostic only.",
        "attempts_without_live_worker_count",
    ),
    (
        "forgestruct_operations_needs_attention",
        "Operations that stopped and wait for a person.",
        "needs_attention_count",
    ),
    (
        "forgestruct_operations_exhausted",
        "Operations that wait for a person because no attempts were left.",
        "exhausted_count",
    ),
    (
        "forgestruct_newest_exhausted_operation_age_seconds",
        "Seconds since an operation last ran out of attempts.",
        "newest_exhausted_age_seconds",
    ),
)


def _append_backlog_metrics(lines: list[str], backlog: dict[str, dict[str, Any]]) -> None:
    _append_prometheus_metric(
        lines,
        "forgestruct_operations_active",
        "Unfinished operations of any age by type and status.",
        [
            ({"operation_type": operation_type, "status": operation_status}, int(count))
            for operation_type, measured in backlog.items()
            for operation_status, count in measured["active_by_status"].items()
        ],
    )
    for name, help_text, field in _BACKLOG_GAUGES:
        _append_prometheus_metric(
            lines,
            name,
            help_text,
            [
                ({"operation_type": operation_type}, measured[field])
                for operation_type, measured in backlog.items()
                if measured[field] is not None
            ],
        )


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

    _append_backlog_metrics(lines, snapshot["operation_backlog"])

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
    for field, help_text in (
        ("total_bytes", "Size of a volume that the API writes to."),
        ("free_bytes", "Free space of a volume that the API writes to."),
        ("reserve_bytes", "Free space below which writes to the volume are refused."),
    ):
        _append_prometheus_metric(
            lines,
            f"forgestruct_volume_{field}",
            help_text,
            [
                ({"volume": volume}, measured[field])
                for volume, measured in sorted(snapshot["volumes"].items())
            ],
        )
    for field, help_text in (
        ("active", "Transfers in progress in the API process that answered this request."),
        ("limit", "Transfers that one API process allows at the same time."),
    ):
        _append_prometheus_metric(
            lines,
            f"forgestruct_transfers_{field}",
            help_text,
            [
                ({"direction": direction}, measured[field])
                for direction, measured in sorted(snapshot["transfers"].items())
            ],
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
    request: Request,
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> dict[str, Any]:
    """Return the complete backlog and rolling-window aggregates to platform operators."""

    settings = get_settings()

    async def collect() -> dict[str, Any]:
        async with AsyncSessionFactory() as session:
            backlog = {
                worker_type: await measure_operation_backlog(
                    session,
                    worker_type,
                    max_attempts=max_attempts,
                    stale_after_seconds=settings.worker_stale_after_seconds,
                )
                for worker_type, max_attempts in (
                    (WorkerType.REGISTRATION, settings.registration_worker_max_attempts),
                    (WorkerType.PROCESSING, settings.processing_worker_max_attempts),
                )
            }
            registrations = await _operation_metrics(
                session, FileRegistrationOperation, backlog[WorkerType.REGISTRATION]
            )
            processing = await _operation_metrics(
                session, ProcessingOperation, backlog[WorkerType.PROCESSING]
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
            "operation_backlog": {
                worker_type.value: asdict(measured) for worker_type, measured in backlog.items()
            },
            "expired_processing_leases": backlog[WorkerType.PROCESSING].expired_lease_count,
            "registration_staging_cleanup": {
                "pending_count": staging_cleanup.pending_count,
                "oldest_pending_age_seconds": staging_cleanup.oldest_age_seconds,
            },
            "discarded_registration_objects": discarded_objects,
            "volumes": await asyncio.to_thread(_measure_volumes, settings),
            # Of the process that answers this request only.
            "transfers": {
                direction: {"active": slots.in_use, "limit": slots.limit}
                for direction, slots in (
                    ("upload", request.app.state.upload_slots),
                    ("download", request.app.state.download_slots),
                )
            },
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
    request: Request,
    _operator: Annotated[User, Depends(require_platform_operator)],
) -> PlainTextResponse:
    """Expose the same diagnostics in Prometheus text exposition format."""

    metrics = await metrics_snapshot(request, _operator)
    return PlainTextResponse(
        _prometheus_metrics_text(metrics),
        media_type="text/plain; version=0.0.4",
    )
