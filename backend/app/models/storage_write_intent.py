from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.file_registration_operation import FileRegistrationOperation
    from backend.app.models.project import Project
    from backend.app.models.reconstruction import ReconstructionJob
    from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation


class StorageWriteIntent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable identity and ownership links for one physical storage object."""

    __tablename__ = "storage_write_intents"

    __table_args__ = (
        CheckConstraint(
            "length(trim(backend)) > 0",
            name="backend_not_blank",
        ),
        CheckConstraint(
            "length(trim(object_key)) > 0",
            name="object_key_not_blank",
        ),
        CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0",
            name="size_bytes_non_negative",
        ),
        CheckConstraint(
            "purged_at IS NULL OR state = 'purged'",
            name="purged_at_state_consistent",
        ),
        CheckConstraint(
            "state <> 'purged' OR purged_at IS NOT NULL",
            name="purged_state_has_timestamp",
        ),
        CheckConstraint(
            "transformation_id IS NULL OR object_kind = 'persistent_storage'",
            name="transformation_object_kind_consistent",
        ),
        CheckConstraint(
            "file_asset_id IS NULL OR object_kind IN "
            "('persistent_storage', 'staging_ready', 'staging_incoming')",
            name="asset_object_kind_consistent",
        ),
        CheckConstraint(
            "registration_operation_id IS NULL OR object_kind IN "
            "('persistent_storage', 'staging_ready', 'staging_incoming')",
            name="registration_object_kind_consistent",
        ),
        CheckConstraint(
            "is_orphan_cleanup = false OR "
            "(file_asset_id IS NULL AND registration_operation_id IS NULL "
            "AND transformation_id IS NULL)",
            name="orphan_cleanup_unassociated",
        ),
        CheckConstraint(
            "project_id IS NULL OR (file_asset_id IS NULL AND registration_operation_id IS NULL "
            "AND transformation_id IS NULL AND object_kind = 'persistent_storage')",
            name="project_object_kind_consistent",
        ),
        CheckConstraint(
            "reconstruction_job_id IS NULL OR (project_id IS NOT NULL AND file_asset_id IS NULL "
            "AND registration_operation_id IS NULL AND transformation_id IS NULL "
            "AND object_kind = 'persistent_storage' AND is_orphan_cleanup = false)",
            name="reconstruction_job_object_kind_consistent",
        ),
        UniqueConstraint(
            "backend",
            "object_kind",
            "object_key",
            name="uq_storage_write_intents_physical_identity",
        ),
        Index("ix_storage_write_intents_file_asset_id", "file_asset_id"),
        Index(
            "ix_storage_write_intents_registration_operation_id",
            "registration_operation_id",
        ),
        Index("ix_storage_write_intents_transformation_id", "transformation_id"),
        Index("ix_storage_write_intents_state_updated_at", "state", "updated_at"),
    )

    backend: Mapped[str] = mapped_column(String(30), nullable=False)
    object_kind: Mapped[StorageWriteIntentObjectKind] = mapped_column(
        database_enum(StorageWriteIntentObjectKind, "storage_write_intent_object_kind"),
        nullable=False,
    )
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    file_asset_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("file_assets.id", ondelete="RESTRICT"),
        nullable=True,
    )
    registration_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("file_registration_operations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    transformation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("xlsx_csv_transformations.id", ondelete="RESTRICT"),
        nullable=True,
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
    is_orphan_cleanup: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    state: Mapped[StorageWriteIntentState] = mapped_column(
        database_enum(StorageWriteIntentState, "storage_write_intent_state"),
        nullable=False,
        default=StorageWriteIntentState.RESERVED,
        server_default=StorageWriteIntentState.RESERVED.value,
    )
    write_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    purge_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    file_asset: Mapped[FileAsset | None] = relationship(
        "FileAsset",
        back_populates="storage_write_intents",
    )
    registration_operation: Mapped[FileRegistrationOperation | None] = relationship(
        "FileRegistrationOperation",
        back_populates="storage_write_intents",
    )
    transformation: Mapped[XlsxCsvTransformation | None] = relationship(
        "XlsxCsvTransformation",
        back_populates="storage_write_intents",
    )
    project: Mapped[Project | None] = relationship("Project")
    reconstruction_job: Mapped[ReconstructionJob | None] = relationship("ReconstructionJob")
