from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    IngestionSourceType,
    IngestionStatus,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from backend.app.models.project import Project

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.file_registration_operation import (
        FileRegistrationOperation,
    )


class IngestionBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single file acquisition operation within a project."""

    __tablename__ = "ingestion_batches"

    __table_args__ = (
        CheckConstraint(
            "(status IN ('pending', 'processing') AND completed_at IS NULL) OR "
            "(status IN ('completed', 'failed', 'cancelled') AND completed_at IS NOT NULL)",
            name="completion_timestamp_consistent",
        ),
        CheckConstraint(
            "expected_file_count IS NULL OR expected_file_count > 0",
            name="expected_file_count_positive",
        ),
        UniqueConstraint(
            "project_id",
            "id",
            name="uq_ingestion_batches_project_id_id",
        ),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    source_type: Mapped[IngestionSourceType] = mapped_column(
        database_enum(IngestionSourceType, "ingestion_source_type"),
        nullable=False,
    )

    status: Mapped[IngestionStatus] = mapped_column(
        database_enum(IngestionStatus, "ingestion_status"),
        nullable=False,
        default=IngestionStatus.PENDING,
        server_default=IngestionStatus.PENDING.value,
    )

    name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    expected_file_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="ingestion_batches",
    )

    file_assets: Mapped[list[FileAsset]] = relationship(
        "FileAsset",
        back_populates="ingestion_batch",
        primaryjoin=lambda: (
            IngestionBatch.id == foreign(Base.metadata.tables["file_assets"].c.ingestion_batch_id)
        ),
        passive_deletes=True,
        overlaps="file_assets,project",
    )

    registration_operations: Mapped[list[FileRegistrationOperation]] = relationship(
        "FileRegistrationOperation",
        back_populates="ingestion_batch",
        primaryjoin=lambda: (
            IngestionBatch.id
            == foreign(Base.metadata.tables["file_registration_operations"].c.ingestion_batch_id)
        ),
        passive_deletes=True,
        overlaps="registration_operations,project",
    )
