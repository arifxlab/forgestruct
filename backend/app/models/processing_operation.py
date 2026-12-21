from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    ProcessingOperationStatus,
    ProcessingOperationType,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.project import Project
    from backend.app.models.reconstruction import ReconstructionJob


class ProcessingOperation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A durable processing operation associated with a registered file asset."""

    __tablename__ = "processing_operations"

    __table_args__ = (
        CheckConstraint(
            "attempt_count >= 0",
            name="attempt_count_non_negative",
        ),
        CheckConstraint(
            "lease_generation >= 0",
            name="lease_generation_non_negative",
        ),
        CheckConstraint(
            "recovery_count >= 0",
            name="recovery_count_non_negative",
        ),
        CheckConstraint(
            "length(trim(operation_key)) > 0",
            name="operation_key_not_blank",
        ),
        CheckConstraint(
            "("
            "status = 'processing' "
            "AND lease_owner IS NOT NULL "
            "AND length(trim(lease_owner)) > 0 "
            "AND lease_expires_at IS NOT NULL"
            ") OR ("
            "status <> 'processing' "
            "AND lease_owner IS NULL "
            "AND lease_expires_at IS NULL"
            ")",
            name="lease_fields_consistent",
        ),
        CheckConstraint(
            "("
            "status = 'retry_wait' AND next_attempt_at IS NOT NULL"
            ") OR ("
            "status <> 'retry_wait' AND next_attempt_at IS NULL"
            ")",
            name="retry_schedule_consistent",
        ),
        UniqueConstraint(
            "file_asset_id",
            "operation_type",
            "operation_key",
            name="uq_processing_operations_file_asset_type_key",
        ),
        UniqueConstraint(
            "project_id",
            "operation_type",
            "operation_key",
            name="uq_processing_operations_project_type_key",
        ),
        UniqueConstraint(
            "reconstruction_job_id",
            "operation_type",
            "operation_key",
            name="uq_processing_operations_reconstruction_job_type_key",
        ),
        UniqueConstraint(
            "modernization_run_id",
            "operation_type",
            "operation_key",
            name="uq_processing_operations_modernization_run_type_key",
        ),
        UniqueConstraint(
            "modernization_run_id",
            name="uq_processing_operations_modernization_run",
        ),
        CheckConstraint(
            "(operation_type = 'project_purge' AND file_asset_id IS NULL "
            "AND project_id IS NOT NULL AND reconstruction_job_id IS NULL "
            "AND modernization_run_id IS NULL) OR "
            "(operation_type IN ('reconstruction_analysis', 'reconstruction_generation', "
            "'reconstruction_validation', "
            "'reconstruction_packaging') "
            "AND file_asset_id IS NULL "
            "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL "
            "AND modernization_run_id IS NULL) OR "
            "(operation_type = 'modernization_analysis' AND file_asset_id IS NULL "
            "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL "
            "AND modernization_run_id IS NOT NULL) OR "
            "(operation_type NOT IN ('project_purge', 'reconstruction_analysis', "
            "'reconstruction_generation', "
            "'reconstruction_validation', 'reconstruction_packaging', 'modernization_analysis') "
            "AND file_asset_id IS NOT NULL AND project_id IS NULL "
            "AND reconstruction_job_id IS NULL AND modernization_run_id IS NULL)",
            name="owner_consistent",
        ),
        ForeignKeyConstraint(
            ["modernization_run_id", "project_id", "reconstruction_job_id"],
            [
                "modernization_runs.id",
                "modernization_runs.parent_project_id",
                "modernization_runs.reconstruction_job_id",
            ],
            name="fk_processing_operations_modernization_owner",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_processing_operations_status_next_attempt",
            "status",
            "next_attempt_at",
        ),
        Index(
            "ix_processing_operations_status_lease_expiry",
            "status",
            "lease_expires_at",
        ),
        Index("ix_processing_operations_created_at", "created_at"),
    )

    file_asset_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    reconstruction_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    modernization_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("modernization_runs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    operation_type: Mapped[ProcessingOperationType] = mapped_column(
        database_enum(
            ProcessingOperationType,
            "processing_operation_type",
        ),
        nullable=False,
    )

    operation_key: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="default",
        server_default="default",
    )

    status: Mapped[ProcessingOperationStatus] = mapped_column(
        database_enum(
            ProcessingOperationStatus,
            "processing_operation_status",
        ),
        nullable=False,
        default=ProcessingOperationStatus.PENDING,
        server_default=ProcessingOperationStatus.PENDING.value,
    )

    attempt_count: Mapped[int] = mapped_column(
        nullable=False,
        default=0,
        server_default="0",
    )

    last_attempt_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_attempt_finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    lease_generation: Mapped[int] = mapped_column(
        nullable=False,
        default=0,
        server_default="0",
    )

    lease_owner: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_error_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    recovery_count: Mapped[int] = mapped_column(
        nullable=False,
        default=0,
        server_default="0",
    )

    last_recovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    file_asset: Mapped[FileAsset | None] = relationship(
        "FileAsset",
        back_populates="processing_operations",
        foreign_keys=[file_asset_id],
    )

    project: Mapped[Project | None] = relationship("Project", foreign_keys=[project_id])
    reconstruction_job: Mapped[ReconstructionJob | None] = relationship(
        "ReconstructionJob",
        foreign_keys=[reconstruction_job_id],
    )
