from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.enums import (
    SecurityAuditAction,
    SecurityAuditActor,
    WorkspaceRole,
    database_enum,
)
from backend.app.models.mixins import UUIDPrimaryKeyMixin


class SecurityAuditEvent(UUIDPrimaryKeyMixin, Base):
    """One authorized security-sensitive change, written in the transaction that makes it.

    Rows are only ever inserted: database triggers reject UPDATE, DELETE and TRUNCATE. No ID here
    is a foreign key, because the record must outlive the file, project, workspace and user. It
    holds IDs only, never an email address, a file name or content.
    """

    __tablename__ = "security_audit_events"

    __table_args__ = (
        CheckConstraint(
            "actor_type <> 'user' OR actor_user_id IS NOT NULL", name="user_identified"
        ),
        Index("ix_security_audit_events_created_at", "created_at"),
        Index("ix_security_audit_events_workspace_created", "workspace_id", "created_at"),
        Index("ix_security_audit_events_actor_created", "actor_user_id", "created_at"),
    )

    action: Mapped[SecurityAuditAction] = mapped_column(
        database_enum(SecurityAuditAction, "security_audit_action"), nullable=False
    )
    actor_type: Mapped[SecurityAuditActor] = mapped_column(
        database_enum(SecurityAuditActor, "security_audit_actor_type"), nullable=False
    )
    # For a user, who signed in. For a script, whom the person who ran it named, or null.
    actor_user_id: Mapped[UUID | None] = mapped_column(nullable=True)
    workspace_id: Mapped[UUID | None] = mapped_column(nullable=True)
    project_id: Mapped[UUID | None] = mapped_column(nullable=True)
    file_asset_id: Mapped[UUID | None] = mapped_column(nullable=True)
    target_user_id: Mapped[UUID | None] = mapped_column(nullable=True)
    previous_role: Mapped[WorkspaceRole | None] = mapped_column(
        database_enum(WorkspaceRole, "security_audit_previous_role"), nullable=True
    )
    new_role: Mapped[WorkspaceRole | None] = mapped_column(
        database_enum(WorkspaceRole, "security_audit_new_role"), nullable=True
    )
    # The API request, or the run of an administration script.
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
