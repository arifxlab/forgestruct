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

# A reason made only of these characters is blank. They are listed instead of left to a character
# class, because what PostgreSQL calls a space depends on the locale of the database. The list is
# every character with the Unicode property White_Space, and the four ASCII separators U+001C to
# U+001F, which together are what Python's str.isspace() accepts.
REASON_WHITESPACE = (
    "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)

_SQL_REASON_WHITESPACE = "".join(f"\\u{ord(character):04x}" for character in REASON_WHITESPACE)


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
            "actor_type <> 'operator' OR (reason IS NOT NULL AND "
            f"octet_length(btrim(reason, E'{_SQL_REASON_WHITESPACE}')) > 0)",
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
