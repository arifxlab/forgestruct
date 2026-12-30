from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.enums import (
    ProcessingOperationActor,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
    database_enum,
)
from backend.app.models.mixins import UUIDPrimaryKeyMixin


class ProcessingOperationEvent(UUIDPrimaryKeyMixin, Base):
    """One retry or recovery of a processing operation, by an operator or by a worker.

    Rows are only ever inserted: database triggers reject UPDATE, DELETE and TRUNCATE. No ID here
    is a foreign key, because purging a file or project, or removing a user, must neither delete
    nor change the record.
    """

    __tablename__ = "processing_operation_events"

    __table_args__ = (
        CheckConstraint(
            "(actor_type = 'operator') = (actor_user_id IS NOT NULL)",
            name="operator_identified",
        ),
        CheckConstraint(
            "(actor_type = 'operator') = (action IN ('retry_requested', 'recovery_requested'))",
            name="action_matches_actor",
        ),
        CheckConstraint(
            "actor_type <> 'operator' OR (reason IS NOT NULL AND reason ~ '[^[:space:]]')",
            name="operator_reason_present",
        ),
        Index("ix_processing_operation_events_operation_created", "operation_id", "created_at"),
        Index("ix_processing_operation_events_project_created", "project_id", "created_at"),
        Index("ix_processing_operation_events_created_at", "created_at"),
    )

    operation_id: Mapped[UUID] = mapped_column(nullable=False)
    operation_type: Mapped[ProcessingOperationType] = mapped_column(
        database_enum(ProcessingOperationType, "event_operation_type"), nullable=False
    )
    project_id: Mapped[UUID | None] = mapped_column(nullable=True)
    file_asset_id: Mapped[UUID | None] = mapped_column(nullable=True)
    actor_type: Mapped[ProcessingOperationActor] = mapped_column(
        database_enum(ProcessingOperationActor, "event_actor_type"), nullable=False
    )
    actor_user_id: Mapped[UUID | None] = mapped_column(nullable=True)
    action: Mapped[ProcessingOperationEventAction] = mapped_column(
        database_enum(ProcessingOperationEventAction, "event_action"), nullable=False
    )
    previous_status: Mapped[ProcessingOperationStatus] = mapped_column(
        database_enum(ProcessingOperationStatus, "event_previous_status"), nullable=False
    )
    new_status: Mapped[ProcessingOperationStatus] = mapped_column(
        database_enum(ProcessingOperationStatus, "event_new_status"), nullable=False
    )
    previous_lease_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    new_lease_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
