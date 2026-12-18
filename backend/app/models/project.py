from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import ProjectStatus, database_enum
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.file_registration_operation import (
        FileRegistrationOperation,
    )
    from backend.app.models.ingestion_batch import IngestionBatch
    from backend.app.models.workspace import Workspace


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A logical workspace for organizing file assets and ingestion."""

    __tablename__ = "projects"

    __table_args__ = (
        CheckConstraint(
            "length(trim(name)) > 0",
            name="name_not_blank",
        ),
        CheckConstraint(
            "(status = 'active' AND archived_at IS NULL) OR "
            "(status = 'archived' AND archived_at IS NOT NULL) OR "
            "status IN ('deleting', 'deleted')",
            name="archive_timestamp_consistent",
        ),
        CheckConstraint(
            "(status IN ('active', 'archived') AND deletion_started_at IS NULL "
            "AND deleted_at IS NULL) OR "
            "(status = 'deleting' AND deletion_started_at IS NOT NULL AND deleted_at IS NULL) OR "
            "(status = 'deleted' AND deletion_started_at IS NOT NULL AND deleted_at IS NOT NULL)",
            name="deletion_timestamps_consistent",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    status: Mapped[ProjectStatus] = mapped_column(
        database_enum(ProjectStatus, "project_status"),
        nullable=False,
        default=ProjectStatus.ACTIVE,
        server_default=ProjectStatus.ACTIVE.value,
    )

    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    deletion_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="projects",
    )

    ingestion_batches: Mapped[list[IngestionBatch]] = relationship(
        "IngestionBatch",
        back_populates="project",
        passive_deletes=True,
    )

    file_assets: Mapped[list[FileAsset]] = relationship(
        "FileAsset",
        back_populates="project",
        passive_deletes=True,
    )

    registration_operations: Mapped[list[FileRegistrationOperation]] = relationship(
        "FileRegistrationOperation",
        back_populates="project",
        passive_deletes=True,
    )
