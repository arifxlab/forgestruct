from uuid import UUID

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.enums import (
    FileRegistrationStatus,
    RegistrationEventAction,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class RegistrationEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One recovery or quarantine decision about a registration.

    The operation ID is deliberately not a foreign key: purging a file deletes its registration,
    but must not delete the record of who requeued or discarded it.
    """

    __tablename__ = "registration_events"

    __table_args__ = (
        Index("ix_registration_events_operation_created", "operation_id", "created_at"),
        Index("ix_registration_events_project_created", "project_id", "created_at"),
    )

    operation_id: Mapped[UUID] = mapped_column(nullable=False)
    project_id: Mapped[UUID] = mapped_column(nullable=False)
    # Null means that ForgeStruct itself acted, for example when it quarantined a file.
    actor_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[RegistrationEventAction] = mapped_column(
        database_enum(RegistrationEventAction, "registration_event_action"), nullable=False
    )
    previous_status: Mapped[FileRegistrationStatus] = mapped_column(
        database_enum(FileRegistrationStatus, "previous_registration_status"), nullable=False
    )
    new_status: Mapped[FileRegistrationStatus] = mapped_column(
        database_enum(FileRegistrationStatus, "new_registration_status"), nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
