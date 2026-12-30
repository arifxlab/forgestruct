"""Complete measurements of unfinished work in the two durable operation queues.

Nothing here is limited to a time window: an operation that has waited for months is exactly what
these numbers must show. They describe the queues only. A stale worker heartbeat is reported, but
only an expired lease ever makes an attempt claimable again.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileRegistrationStatus,
    ProcessingOperationStatus,
    WorkerType,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_worker import WorkerProcess
from backend.app.services.processing_worker_registry import ACTIVE_WORKER_STATES

_EXHAUSTED_ERROR_CODES = {
    WorkerType.REGISTRATION: "REGISTRATION_ATTEMPTS_EXHAUSTED",
    WorkerType.PROCESSING: "PROCESSING_ATTEMPTS_EXHAUSTED",
}


@dataclass(frozen=True, slots=True)
class OperationBacklog:
    """The state of one queue. An age is None when no operation is in that state."""

    active_by_status: dict[str, int]
    oldest_pending_age_seconds: float | None
    oldest_claimable_age_seconds: float | None
    due_retry_count: int
    oldest_due_retry_age_seconds: float | None
    oldest_active_attempt_age_seconds: float | None
    expired_lease_count: int
    attempts_without_live_worker_count: int
    needs_attention_count: int
    exhausted_count: int
    newest_exhausted_age_seconds: float | None


def _age(value: Any) -> float | None:
    return round(max(0.0, float(value)), 3) if value is not None else None


async def measure_operation_backlog(
    session: AsyncSession,
    worker_type: WorkerType,
    *,
    max_attempts: int,
    stale_after_seconds: int,
) -> OperationBacklog:
    """Measure every unfinished operation of one queue in one consistent query."""

    model: Any
    statuses: type[FileRegistrationStatus] | type[ProcessingOperationStatus]
    if worker_type is WorkerType.REGISTRATION:
        model, statuses = FileRegistrationOperation, FileRegistrationStatus
    else:
        model, statuses = ProcessingOperation, ProcessingOperationStatus

    now = select(func.clock_timestamp().label("now")).cte("clock").prefix_with("MATERIALIZED")
    clock = now.c.now

    def seconds_since(moment: ColumnElement[Any]) -> ColumnElement[Any]:
        return func.extract("epoch", func.max(clock) - moment)

    pending = model.status == statuses.PENDING
    retry_wait = model.status == statuses.RETRY_WAIT
    processing = model.status == statuses.PROCESSING
    needs_attention = model.status == statuses.NEEDS_ATTENTION
    due_retry = and_(retry_wait, model.next_attempt_at <= clock)
    exhausted = and_(
        needs_attention,
        or_(
            model.attempt_count >= max_attempts,
            # Stopped by a limit that was lower than today's.
            model.last_error_code == _EXHAUSTED_ERROR_CODES[worker_type],
        ),
    )
    live_worker = (
        select(WorkerProcess.worker_id)
        .where(
            WorkerProcess.worker_id == model.lease_owner,
            WorkerProcess.worker_type == worker_type.value,
            WorkerProcess.state.in_(ACTIVE_WORKER_STATES),
            WorkerProcess.heartbeat_at >= clock - timedelta(seconds=stale_after_seconds),
        )
        .correlate(model, now)
        .exists()
    )

    row = (
        await session.execute(
            select(
                func.count().filter(pending).label("pending"),
                func.count().filter(retry_wait).label("retry_wait"),
                func.count().filter(processing).label("processing"),
                seconds_since(func.min(model.created_at).filter(or_(pending, retry_wait))).label(
                    "oldest_pending"
                ),
                seconds_since(
                    func.least(
                        func.min(model.created_at).filter(pending),
                        func.min(model.next_attempt_at).filter(due_retry),
                    )
                ).label("oldest_claimable"),
                func.count().filter(due_retry).label("due_retries"),
                seconds_since(func.min(model.next_attempt_at).filter(due_retry)).label(
                    "oldest_due_retry"
                ),
                seconds_since(func.min(model.last_attempt_started_at).filter(processing)).label(
                    "oldest_attempt"
                ),
                func.count()
                .filter(processing, model.lease_expires_at <= clock)
                .label("expired_leases"),
                func.count()
                .filter(processing, model.lease_expires_at > clock, ~live_worker)
                .label("without_live_worker"),
                func.count().filter(needs_attention).label("needs_attention"),
                func.count().filter(exhausted).label("exhausted"),
                # Nothing changes such a row any more, so this is when its last attempt ended.
                seconds_since(func.max(model.updated_at).filter(exhausted)).label(
                    "newest_exhausted"
                ),
            )
            .select_from(model)
            .join(now, model.id.is_not(None))
            .where(
                model.status.in_(
                    [
                        statuses.PENDING,
                        statuses.RETRY_WAIT,
                        statuses.PROCESSING,
                        statuses.NEEDS_ATTENTION,
                    ]
                )
            )
        )
    ).one()
    return OperationBacklog(
        active_by_status={
            statuses.PENDING.value: int(row.pending),
            statuses.PROCESSING.value: int(row.processing),
            statuses.RETRY_WAIT.value: int(row.retry_wait),
        },
        oldest_pending_age_seconds=_age(row.oldest_pending),
        oldest_claimable_age_seconds=_age(row.oldest_claimable),
        due_retry_count=int(row.due_retries),
        oldest_due_retry_age_seconds=_age(row.oldest_due_retry),
        oldest_active_attempt_age_seconds=_age(row.oldest_attempt),
        expired_lease_count=int(row.expired_leases),
        attempts_without_live_worker_count=int(row.without_live_worker),
        needs_attention_count=int(row.needs_attention),
        exhausted_count=int(row.exhausted),
        newest_exhausted_age_seconds=_age(row.newest_exhausted),
    )
