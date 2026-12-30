"""Platform-operator visibility and recovery for durable processing operations."""

import asyncio
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.disk_capacity import has_free_space
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.services.processing_operation_events import (
    OperationStateBefore,
    normalize_manual_reason,
    record_processing_operation_event,
)
from backend.app.services.processing_operation_failure import (
    STORAGE_CAPACITY_UNAVAILABLE,
    calculate_processing_retry_delay,
)
from backend.app.services.processing_worker_registry import (
    processing_workers_have_free_space,
    worker_processes_health,
)

logger = get_logger(__name__)


class OperationNotFoundError(LookupError):
    """Raised when an operation does not exist."""


class OperationNotEligibleError(ValueError):
    """Raised when an operator action is not safe for the current operation state."""


@dataclass(frozen=True, slots=True)
class OperationActionResult:
    status: ProcessingOperationStatus
    outcome: str
    next_attempt_at: datetime | None = None
    lease_generation: int | None = None


def _asset_is_eligible(
    operation_type: ProcessingOperationType,
    asset_status: FileAssetStatus | None,
) -> bool:
    if asset_status is None:
        return False
    if operation_type == ProcessingOperationType.FILE_PURGE:
        return asset_status == FileAssetStatus.DELETED
    return asset_status != FileAssetStatus.DELETED


def _retry_delay(settings: Settings, attempt_count: int) -> float:
    return calculate_processing_retry_delay(
        attempt_count=attempt_count,
        initial_delay_seconds=settings.processing_retry_initial_delay_seconds,
        backoff_multiplier=settings.processing_retry_backoff_multiplier,
        max_delay_seconds=settings.processing_retry_max_delay_seconds,
        jitter_ratio=settings.processing_retry_jitter_ratio,
        random_sample=random.random(),
    )


async def processing_operations_dashboard(session: AsyncSession) -> dict[str, Any]:
    """Return current PostgreSQL-backed queue health and recent safe diagnostics."""

    rows = await session.execute(
        select(ProcessingOperation.status, func.count()).group_by(ProcessingOperation.status)
    )
    counts = {status.value: 0 for status in ProcessingOperationStatus}
    counts.update({status.value: int(count) for status, count in rows})
    pending_age = await session.scalar(
        select(
            func.extract(
                "epoch",
                func.clock_timestamp() - func.min(ProcessingOperation.created_at),
            )
        ).where(
            ProcessingOperation.status.in_(
                [ProcessingOperationStatus.PENDING, ProcessingOperationStatus.RETRY_WAIT]
            )
        )
    )
    expired_leases = await session.scalar(
        select(func.count()).where(
            ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
            ProcessingOperation.lease_expires_at <= func.clock_timestamp(),
        )
    )
    due_retries = await session.scalar(
        select(func.count()).where(
            ProcessingOperation.status == ProcessingOperationStatus.RETRY_WAIT,
            ProcessingOperation.next_attempt_at <= func.clock_timestamp(),
        )
    )
    oldest_due_retry_age = await session.scalar(
        select(
            func.extract(
                "epoch",
                func.clock_timestamp() - func.min(ProcessingOperation.next_attempt_at),
            )
        ).where(
            ProcessingOperation.status == ProcessingOperationStatus.RETRY_WAIT,
            ProcessingOperation.next_attempt_at <= func.clock_timestamp(),
        )
    )
    failures = await session.execute(
        select(
            ProcessingOperation.id,
            ProcessingOperation.file_asset_id,
            ProcessingOperation.project_id,
            ProcessingOperation.operation_type,
            ProcessingOperation.status,
            ProcessingOperation.attempt_count,
            ProcessingOperation.last_error_code,
            ProcessingOperation.last_error,
            ProcessingOperation.updated_at,
        )
        .where(
            ProcessingOperation.status.in_(
                [ProcessingOperationStatus.FAILED, ProcessingOperationStatus.NEEDS_ATTENTION]
            )
        )
        .order_by(ProcessingOperation.updated_at.desc(), ProcessingOperation.id)
        .limit(10)
    )
    return {
        "counts": counts,
        "pending_count": counts[ProcessingOperationStatus.PENDING.value]
        + counts[ProcessingOperationStatus.RETRY_WAIT.value],
        "processing_count": counts[ProcessingOperationStatus.PROCESSING.value],
        "oldest_pending_age_seconds": round(float(pending_age), 3)
        if pending_age is not None
        else None,
        "expired_lease_count": int(expired_leases or 0),
        "due_retry_count": int(due_retries or 0),
        "oldest_due_retry_age_seconds": round(float(oldest_due_retry_age), 3)
        if oldest_due_retry_age is not None
        else None,
        "workers": await worker_processes_health(
            session,
            stale_after_seconds=get_settings().worker_stale_after_seconds,
        ),
        "recent_failures": [
            {
                "id": operation_id,
                "file_asset_id": file_asset_id,
                "project_id": project_id,
                "operation_type": operation_type.value,
                "status": operation_status.value,
                "attempt_count": attempt_count,
                "last_error_code": error_code,
                "last_error": error,
                "updated_at": updated_at,
            }
            for (
                operation_id,
                file_asset_id,
                project_id,
                operation_type,
                operation_status,
                attempt_count,
                error_code,
                error,
                updated_at,
            ) in failures
        ],
    }


async def list_processing_operations(
    session: AsyncSession,
    *,
    status: ProcessingOperationStatus | None,
    operation_type: ProcessingOperationType | None,
    workspace_id: UUID | None,
    project_id: UUID | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """List operations using bounded filters and stable offset pagination."""

    resolved_project_id = func.coalesce(ProcessingOperation.project_id, FileAsset.project_id)
    statement = (
        select(
            ProcessingOperation,
            resolved_project_id,
            Project.workspace_id,
        )
        .outerjoin(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
        .join(Project, Project.id == resolved_project_id)
    )
    predicates = []
    if status is not None:
        predicates.append(ProcessingOperation.status == status)
    if operation_type is not None:
        predicates.append(ProcessingOperation.operation_type == operation_type)
    if workspace_id is not None:
        predicates.append(Project.workspace_id == workspace_id)
    if project_id is not None:
        predicates.append(resolved_project_id == project_id)
    if predicates:
        statement = statement.where(*predicates)
    total = int(await session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    result = await session.execute(
        statement.order_by(ProcessingOperation.created_at.desc(), ProcessingOperation.id)
        .limit(limit)
        .offset(offset)
    )
    return [
        _operation_payload(operation, project_id=project, workspace_id=workspace)
        for operation, project, workspace in result
    ], total


def _operation_payload(
    operation: ProcessingOperation,
    *,
    project_id: UUID,
    workspace_id: UUID,
) -> dict[str, Any]:
    return {
        "id": operation.id,
        "file_asset_id": operation.file_asset_id,
        "project_id": project_id,
        "workspace_id": workspace_id,
        "operation_type": operation.operation_type.value,
        "status": operation.status.value,
        "attempt_count": operation.attempt_count,
        "lease_generation": operation.lease_generation,
        "lease_expires_at": operation.lease_expires_at,
        "next_attempt_at": operation.next_attempt_at,
        "last_attempt_started_at": operation.last_attempt_started_at,
        "last_attempt_finished_at": operation.last_attempt_finished_at,
        "last_error_code": operation.last_error_code,
        "last_error": operation.last_error,
        "recovery_count": operation.recovery_count,
        "last_recovered_at": operation.last_recovered_at,
        "created_at": operation.created_at,
        "updated_at": operation.updated_at,
    }


async def get_processing_operation_details(
    session: AsyncSession,
    operation_id: UUID,
) -> dict[str, Any]:
    result = await session.execute(
        select(
            ProcessingOperation,
            func.coalesce(ProcessingOperation.project_id, FileAsset.project_id),
            Project.workspace_id,
        )
        .outerjoin(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
        .join(
            Project,
            Project.id == func.coalesce(ProcessingOperation.project_id, FileAsset.project_id),
        )
        .where(ProcessingOperation.id == operation_id)
    )
    row = result.one_or_none()
    if row is None:
        raise OperationNotFoundError
    operation, project_id, workspace_id = row
    return _operation_payload(operation, project_id=project_id, workspace_id=workspace_id)


async def _locked_operation(
    session: AsyncSession,
    operation_id: UUID,
) -> ProcessingOperation:
    operation = await session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.id == operation_id).with_for_update()
    )
    if operation is None:
        raise OperationNotFoundError
    return operation


async def _asset_status(
    session: AsyncSession,
    operation: ProcessingOperation,
) -> FileAssetStatus | None:
    return await session.scalar(
        select(FileAsset.status).where(FileAsset.id == operation.file_asset_id)
    )


async def recover_processing_operation(
    session: AsyncSession,
    operation_id: UUID,
    *,
    actor_user_id: UUID,
    reason: str,
    settings: Settings | None = None,
) -> OperationActionResult:
    """Fence and schedule an expired operation after revalidating its database state."""

    if session.in_transaction():
        raise RuntimeError("Recovery service requires ownership of the session transaction.")
    reason = normalize_manual_reason(reason)
    effective_settings = settings or get_settings()
    async with session.begin():
        operation = await _locked_operation(session, operation_id)
        now = await session.scalar(select(func.clock_timestamp()))
        if (
            operation.status != ProcessingOperationStatus.PROCESSING
            or operation.lease_expires_at is None
            or now is None
            or operation.lease_expires_at > now
        ):
            logger.info(
                "Processing operation recovery was not eligible",
                extra={
                    "event": "processing_operation_recovery_skipped",
                    "operation_id": operation_id,
                },
            )
            raise OperationNotEligibleError("Operation does not have an expired processing lease.")
        asset_status = await _asset_status(session, operation)
        if not _asset_is_eligible(operation.operation_type, asset_status):
            logger.info(
                "Processing operation recovery was not eligible",
                extra={
                    "event": "processing_operation_recovery_skipped",
                    "operation_id": operation_id,
                },
            )
            raise OperationNotEligibleError("The operation is not eligible for its file state.")

        before = OperationStateBefore.of(operation)
        operation.lease_generation += 1
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.last_attempt_finished_at = now
        operation.recovery_count += 1
        operation.last_recovered_at = now
        if operation.attempt_count >= effective_settings.processing_worker_max_attempts:
            operation.status = ProcessingOperationStatus.NEEDS_ATTENTION
            operation.next_attempt_at = None
            operation.last_error_code = operation.last_error_code or "PROCESSING_ATTEMPTS_EXHAUSTED"
            operation.last_error = operation.last_error or (
                "The processing worker lease expired after the attempt limit was reached."
            )
            outcome = "needs_attention"
        else:
            delay = _retry_delay(effective_settings, operation.attempt_count)
            operation.status = ProcessingOperationStatus.RETRY_WAIT
            operation.next_attempt_at = now + timedelta(seconds=delay)
            outcome = "retry_scheduled"
        record_processing_operation_event(
            session,
            operation,
            action=ProcessingOperationEventAction.RECOVERY_REQUESTED,
            before=before,
            actor_user_id=actor_user_id,
            reason=reason,
            occurred_at=now,
        )
        await session.flush()
        result = OperationActionResult(
            status=operation.status,
            outcome=outcome,
            next_attempt_at=operation.next_attempt_at,
            lease_generation=operation.lease_generation,
        )

    logger.warning(
        "Expired processing operation recovered",
        extra={
            "event": "processing_operation_recovered",
            "operation_id": operation_id,
            "outcome": result.outcome,
            "status": result.status.value,
            "lease_generation": result.lease_generation,
        },
    )
    return result


def _is_exhausted_by_full_storage(operation: ProcessingOperation) -> bool:
    return (
        operation.status == ProcessingOperationStatus.NEEDS_ATTENTION
        and operation.last_error_code == STORAGE_CAPACITY_UNAVAILABLE
    )


async def _require_free_storage(session: AsyncSession, settings: Settings) -> None:
    """Refuse while the storage volume, or a volume of any live worker, is below its reserve.

    The volumes can fill up again right after this check. Then the attempts are used up as before
    and the operation returns to needs_attention, with nothing lost.
    """

    reserves = [(settings.storage_local_path, settings.storage_min_free_bytes)]
    if not await asyncio.to_thread(has_free_space, reserves):
        raise OperationNotEligibleError("The storage volume still has too little free space.")
    if not await processing_workers_have_free_space(
        session, stale_after_seconds=settings.worker_stale_after_seconds
    ):
        raise OperationNotEligibleError(
            "No processing worker is running, or one still reports too little free space."
        )


async def retry_failed_processing_operation(
    session: AsyncSession,
    operation_id: UUID,
    *,
    actor_user_id: UUID,
    reason: str,
    settings: Settings | None = None,
) -> OperationActionResult:
    """Schedule an eligible failed operation using the worker's configured backoff.

    An operation that used up its attempts because storage was full is also eligible, once storage
    has free space. The attempts say nothing about the operation itself, so it starts again with
    all of them. Its history keeps the number that it had used.
    """

    if session.in_transaction():
        raise RuntimeError("Retry service requires ownership of the session transaction.")
    reason = normalize_manual_reason(reason)
    effective_settings = settings or get_settings()
    async with session.begin():
        operation = await _locked_operation(session, operation_id)
        is_exhausted_by_full_storage = _is_exhausted_by_full_storage(operation)
        if is_exhausted_by_full_storage:
            if operation.file_asset_id is None:
                raise OperationNotEligibleError(
                    "The job of this operation has ended. Start a new job instead."
                )
        elif operation.status != ProcessingOperationStatus.FAILED:
            raise OperationNotEligibleError("Only failed operations can be retried.")
        elif operation.attempt_count >= effective_settings.processing_worker_max_attempts:
            raise OperationNotEligibleError("The operation has reached its retry limit.")
        asset_status = await _asset_status(session, operation)
        if not _asset_is_eligible(operation.operation_type, asset_status):
            raise OperationNotEligibleError("The operation is not eligible for its file state.")
        if is_exhausted_by_full_storage:
            await _require_free_storage(session, effective_settings)
        now = await session.scalar(select(func.clock_timestamp()))
        if now is None:
            raise RuntimeError("Database clock returned no timestamp while retrying an operation.")
        before = OperationStateBefore.of(operation)
        delay = (
            0.0
            if is_exhausted_by_full_storage
            else _retry_delay(effective_settings, operation.attempt_count)
        )
        operation.status = ProcessingOperationStatus.RETRY_WAIT
        operation.next_attempt_at = now + timedelta(seconds=delay)
        operation.lease_generation += 1
        record_processing_operation_event(
            session,
            operation,
            action=ProcessingOperationEventAction.RETRY_REQUESTED,
            before=before,
            actor_user_id=actor_user_id,
            reason=reason,
            occurred_at=now,
        )
        if is_exhausted_by_full_storage:
            # After the event, which records how many attempts were used.
            operation.attempt_count = 0
        await session.flush()
        result = OperationActionResult(
            status=operation.status,
            outcome="retry_scheduled",
            next_attempt_at=operation.next_attempt_at,
            lease_generation=operation.lease_generation,
        )
    logger.info(
        "Failed processing operation retry scheduled",
        extra={
            "event": "processing_operation_manual_retry_scheduled",
            "operation_id": operation_id,
            "outcome": result.outcome,
            "next_attempt_at": result.next_attempt_at,
        },
    )
    return result
