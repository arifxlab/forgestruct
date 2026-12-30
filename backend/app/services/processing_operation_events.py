"""The append-only record of who retried or recovered a processing operation, and why."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    ProcessingOperationActor,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_operation_event import (
    REASON_WHITESPACE,
    ProcessingOperationEvent,
)

MAX_REASON_LENGTH = 500


class OperationReasonError(ValueError):
    """Raised when a manual action has no usable reason."""


def normalize_manual_reason(reason: str | None) -> str:
    """Return the trimmed reason of a manual action, or refuse it.

    The database refuses the same blank reasons, by the same list of characters.
    """

    normalized = (reason or "").strip(REASON_WHITESPACE)
    if not normalized:
        raise OperationReasonError("A manual retry or recovery needs a reason.")
    if len(normalized) > MAX_REASON_LENGTH:
        raise OperationReasonError(f"The reason is longer than {MAX_REASON_LENGTH} characters.")
    return normalized


_OPERATOR_ACTIONS = frozenset(
    {
        ProcessingOperationEventAction.RETRY_REQUESTED,
        ProcessingOperationEventAction.RECOVERY_REQUESTED,
    }
)


@dataclass(frozen=True, slots=True)
class OperationStateBefore:
    """What an event must remember about an operation from before it was changed."""

    status: ProcessingOperationStatus
    lease_generation: int
    lease_owner: str | None

    @classmethod
    def of(cls, operation: ProcessingOperation) -> "OperationStateBefore":
        return cls(operation.status, operation.lease_generation, operation.lease_owner)


def record_processing_operation_event(
    session: AsyncSession,
    operation: ProcessingOperation,
    *,
    action: ProcessingOperationEventAction,
    before: OperationStateBefore,
    actor_user_id: UUID | None,
    reason: str,
    occurred_at: datetime,
) -> None:
    """Add the event to the transaction that changes the operation, so both commit or neither."""

    is_operator_action = action in _OPERATOR_ACTIONS
    session.add(
        ProcessingOperationEvent(
            operation_id=operation.id,
            operation_type=operation.operation_type,
            project_id=(
                select(FileAsset.project_id)
                .where(FileAsset.id == operation.file_asset_id)
                .scalar_subquery()
                if operation.file_asset_id is not None
                else operation.project_id
            ),
            file_asset_id=operation.file_asset_id,
            actor_type=(
                ProcessingOperationActor.OPERATOR
                if is_operator_action
                else ProcessingOperationActor.SYSTEM
            ),
            actor_user_id=actor_user_id,
            action=action,
            previous_status=before.status,
            new_status=operation.status,
            previous_lease_generation=before.lease_generation,
            new_lease_generation=operation.lease_generation,
            previous_lease_owner=before.lease_owner,
            attempt_count=operation.attempt_count,
            error_code=operation.last_error_code,
            reason=(
                normalize_manual_reason(reason)
                if is_operator_action
                else reason[:MAX_REASON_LENGTH]
            ),
            created_at=occurred_at,
        )
    )


async def list_processing_operation_events(
    session: AsyncSession,
    *,
    operation_id: UUID | None,
    project_id: UUID | None,
    limit: int,
    offset: int,
) -> tuple[Sequence[ProcessingOperationEvent], int]:
    """List events, newest first, whether or not their operation still exists."""

    predicates = []
    if operation_id is not None:
        predicates.append(ProcessingOperationEvent.operation_id == operation_id)
    if project_id is not None:
        predicates.append(ProcessingOperationEvent.project_id == project_id)
    total = await session.scalar(
        select(func.count()).select_from(ProcessingOperationEvent).where(*predicates)
    )
    events = await session.scalars(
        select(ProcessingOperationEvent)
        .where(*predicates)
        .order_by(ProcessingOperationEvent.created_at.desc(), ProcessingOperationEvent.id)
        .limit(limit)
        .offset(offset)
    )
    return events.all(), int(total or 0)
