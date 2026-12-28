"""Explicit recovery of registrations that no worker will finish by itself.

Every action locks the project and the registration, raises the lease generation so that a worker
from an earlier attempt cannot finalize anything, and records who did what in the same transaction.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileRegistrationStatus,
    MalwareScanStatus,
    ProjectStatus,
    RegistrationEventAction,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.project import Project
from backend.app.models.registration_event import RegistrationEvent
from backend.app.models.storage_write_intent import StorageWriteIntent

RETRYABLE_STATUSES = frozenset(
    {
        FileRegistrationStatus.FAILED,
        FileRegistrationStatus.NEEDS_ATTENTION,
        FileRegistrationStatus.QUARANTINED,
    }
)
DISCARDABLE_STATUSES = frozenset(
    {
        FileRegistrationStatus.PENDING,
        FileRegistrationStatus.RETRY_WAIT,
        FileRegistrationStatus.FAILED,
        FileRegistrationStatus.NEEDS_ATTENTION,
        FileRegistrationStatus.QUARANTINED,
    }
)


class RegistrationNotFoundError(LookupError):
    """Raised when the registration does not exist, or not in the given project."""


class RegistrationNotEligibleError(ValueError):
    """Raised when an action is not safe in the registration's current state."""


class QuarantinePermissionError(PermissionError):
    """Raised when the caller may not decide about quarantined content."""


@dataclass(frozen=True, slots=True)
class RegistrationPage:
    items: Sequence[FileRegistrationOperation]
    total: int


async def list_registrations(
    session: AsyncSession,
    *,
    project_id: UUID | None = None,
    ingestion_batch_id: UUID | None = None,
    statuses: Collection[FileRegistrationStatus] = (),
    limit: int,
    offset: int,
) -> RegistrationPage:
    filters = []
    if project_id is not None:
        filters.append(FileRegistrationOperation.project_id == project_id)
    if ingestion_batch_id is not None:
        filters.append(FileRegistrationOperation.ingestion_batch_id == ingestion_batch_id)
    if statuses:
        filters.append(FileRegistrationOperation.status.in_(statuses))
    # A deleted file's registration is only a tombstone until the purge removes it.
    filters.append(FileRegistrationOperation.original_filename.is_not(None))
    total = await session.scalar(
        select(func.count()).select_from(FileRegistrationOperation).where(*filters)
    )
    items = await session.scalars(
        select(FileRegistrationOperation)
        .where(*filters)
        .order_by(FileRegistrationOperation.created_at.desc(), FileRegistrationOperation.id)
        .limit(limit)
        .offset(offset)
    )
    return RegistrationPage(items=items.all(), total=int(total or 0))


async def list_registration_events(
    session: AsyncSession, operation_id: UUID
) -> Sequence[RegistrationEvent]:
    return (
        await session.scalars(
            select(RegistrationEvent)
            .where(RegistrationEvent.operation_id == operation_id)
            .order_by(RegistrationEvent.created_at, RegistrationEvent.id)
            .limit(200)
        )
    ).all()


async def _lock_registration(
    session: AsyncSession, operation_id: UUID, project_id: UUID | None
) -> FileRegistrationOperation:
    """Lock the project before the registration, in the order that project deletion uses."""

    owner_id = await session.scalar(
        select(FileRegistrationOperation.project_id).where(
            FileRegistrationOperation.id == operation_id
        )
    )
    if owner_id is None or project_id not in (None, owner_id):
        raise RegistrationNotFoundError("The registration does not exist.")
    project_status = await session.scalar(
        select(Project.status).where(Project.id == owner_id).with_for_update(read=True)
    )
    if project_status in (None, ProjectStatus.DELETING, ProjectStatus.DELETED):
        raise RegistrationNotFoundError("The registration's project no longer exists.")
    operation: FileRegistrationOperation | None = await session.scalar(
        select(FileRegistrationOperation)
        .where(FileRegistrationOperation.id == operation_id)
        .with_for_update()
    )
    if operation is None or operation.staging_key is None:
        raise RegistrationNotFoundError("The registration does not exist.")
    return operation


async def _content_is_recorded(session: AsyncSession, operation_id: UUID) -> bool:
    """Whether a published copy should still exist; the worker verifies its actual bytes."""

    return (
        await session.scalar(
            select(StorageWriteIntent.id)
            .where(
                StorageWriteIntent.registration_operation_id == operation_id,
                StorageWriteIntent.object_kind.in_(
                    (
                        StorageWriteIntentObjectKind.STAGING_READY,
                        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    )
                ),
                StorageWriteIntent.state == StorageWriteIntentState.PUBLISHED,
            )
            .limit(1)
        )
        is not None
    )


def _record_event(
    session: AsyncSession,
    operation: FileRegistrationOperation,
    *,
    action: RegistrationEventAction,
    previous_status: FileRegistrationStatus,
    actor_user_id: UUID | None,
    reason: str | None,
) -> None:
    session.add(
        RegistrationEvent(
            operation_id=operation.id,
            project_id=operation.project_id,
            actor_user_id=actor_user_id,
            action=action,
            previous_status=previous_status,
            new_status=operation.status,
            error_code=operation.last_error_code,
            reason=(reason or "").strip()[:500] or None,
        )
    )


async def retry_registration(
    session: AsyncSession,
    operation_id: UUID,
    *,
    project_id: UUID | None,
    actor_user_id: UUID,
    may_manage_quarantine: bool,
    scanning_enabled: bool,
    reason: str | None = None,
) -> FileRegistrationOperation:
    """Requeue a stopped registration with a fresh set of attempts.

    A quarantined file is only scanned again. Nothing can release it without a clean verdict.
    """

    async with session.begin():
        operation = await _lock_registration(session, operation_id, project_id)
        previous_status = operation.status
        if previous_status not in RETRYABLE_STATUSES:
            raise RegistrationNotEligibleError(
                "Only failed, stopped or quarantined registrations can be retried."
            )
        quarantined = previous_status == FileRegistrationStatus.QUARANTINED
        if quarantined and not may_manage_quarantine:
            raise QuarantinePermissionError("Only a manager may rescan quarantined content.")
        if quarantined and not scanning_enabled:
            raise RegistrationNotEligibleError(
                "Quarantined content cannot be rescanned while malware scanning is disabled."
            )
        if not await _content_is_recorded(session, operation.id):
            raise RegistrationNotEligibleError(
                "The uploaded content no longer exists. Discard this registration and upload "
                "the file again."
            )

        operation.status = FileRegistrationStatus.PENDING
        _record_event(
            session,
            operation,
            action=(
                RegistrationEventAction.RESCAN_REQUESTED
                if quarantined
                else RegistrationEventAction.RETRY_REQUESTED
            ),
            previous_status=previous_status,
            actor_user_id=actor_user_id,
            reason=reason,
        )
        operation.attempt_count = 0
        operation.lease_generation += 1
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        if operation.scan_status == MalwareScanStatus.INFECTED:
            operation.scan_status = MalwareScanStatus.NOT_SCANNED
            operation.scan_engine = None
            operation.scan_signature = None
            operation.scanned_at = None
        await session.flush()
        await session.refresh(operation)
    return operation


async def discard_registration(
    session: AsyncSession,
    operation_id: UUID,
    *,
    project_id: UUID | None,
    actor_user_id: UUID | None,
    may_manage_quarantine: bool,
    reason: str | None = None,
    action: RegistrationEventAction = RegistrationEventAction.DISCARDED,
) -> FileRegistrationOperation:
    """Give up a registration that no worker holds. Its content is deleted afterwards.

    Its idempotency key keeps returning this registration, so a late repetition of the old
    request cannot bring the file back. A new upload needs a new key.
    """

    async with session.begin():
        operation = await _lock_registration(session, operation_id, project_id)
        await discard_locked_registration(
            session,
            operation,
            actor_user_id=actor_user_id,
            may_manage_quarantine=may_manage_quarantine,
            reason=reason,
            action=action,
        )
        await session.flush()
        await session.refresh(operation)
    return operation


async def discard_locked_registration(
    session: AsyncSession,
    operation: FileRegistrationOperation,
    *,
    actor_user_id: UUID | None,
    may_manage_quarantine: bool,
    reason: str | None = None,
    action: RegistrationEventAction = RegistrationEventAction.DISCARDED,
) -> None:
    previous_status = operation.status
    if previous_status not in DISCARDABLE_STATUSES:
        raise RegistrationNotEligibleError(
            "Completed, discarded and currently processed registrations cannot be discarded."
        )
    if previous_status == FileRegistrationStatus.QUARANTINED and not may_manage_quarantine:
        raise QuarantinePermissionError("Only a manager may discard quarantined content.")
    operation.status = FileRegistrationStatus.DISCARDED
    operation.lease_generation += 1
    operation.next_attempt_at = None
    _record_event(
        session,
        operation,
        action=action,
        previous_status=previous_status,
        actor_user_id=actor_user_id,
        reason=reason,
    )
