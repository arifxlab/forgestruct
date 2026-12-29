from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import FileRegistrationStatus, database_enum
from backend.app.models.mixins import FileInspectionMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.ingestion_batch import IngestionBatch
    from backend.app.models.project import Project
    from backend.app.models.storage_write_intent import StorageWriteIntent


class FileRegistrationOperation(UUIDPrimaryKeyMixin, TimestampMixin, FileInspectionMixin, Base):
    """A durable, recoverable attempt to register a staged file."""

    __tablename__ = "file_registration_operations"

    __table_args__ = (
        CheckConstraint(
            "length(trim(idempotency_key)) > 0",
            name="idempotency_key_not_blank",
        ),
        CheckConstraint(
            "length(request_fingerprint) = 64",
            name="request_fingerprint_length_valid",
        ),
        CheckConstraint(
            "length(trim(staging_key)) > 0",
            name="staging_key_not_blank",
        ),
        CheckConstraint(
            "length(trim(original_filename)) > 0",
            name="original_filename_not_blank",
        ),
        CheckConstraint(
            "size_bytes >= 0",
            name="size_bytes_non_negative",
        ),
        CheckConstraint(
            "length(sha256) = 64",
            name="sha256_length_valid",
        ),
        CheckConstraint(
            "length(trim(storage_backend)) > 0",
            name="storage_backend_not_blank",
        ),
        CheckConstraint(
            "length(trim(storage_key)) > 0",
            name="storage_key_not_blank",
        ),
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
        CheckConstraint(
            "status <> 'completed' OR scan_status <> 'infected'",
            name="infected_never_completed",
        ),
        CheckConstraint(
            "status <> 'quarantined' OR scan_status = 'infected'",
            name="quarantined_is_infected",
        ),
        UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_file_registration_operations_project_idempotency",
        ),
        UniqueConstraint(
            "staging_key",
            name="uq_file_registration_operations_staging_key",
        ),
        UniqueConstraint(
            "storage_backend",
            "storage_key",
            name="uq_file_registration_operations_storage_location",
        ),
        ForeignKeyConstraint(
            ["project_id", "ingestion_batch_id"],
            ["ingestion_batches.project_id", "ingestion_batches.id"],
            name="fk_file_registration_operations_batch_project_consistency",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_file_registration_operations_status_next_attempt",
            "status",
            "next_attempt_at",
        ),
        Index(
            "ix_file_registration_operations_status_lease_expiry",
            "status",
            "lease_expires_at",
        ),
        Index("ix_file_registration_operations_created_at", "created_at"),
        Index(
            "uq_file_registration_operations_batch_relative_path",
            "ingestion_batch_id",
            "relative_path",
            unique=True,
            postgresql_where=text("relative_path IS NOT NULL AND status <> 'discarded'"),
        ),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    ingestion_batch_id: Mapped[UUID | None] = mapped_column(
        nullable=True,
        index=True,
    )

    status: Mapped[FileRegistrationStatus] = mapped_column(
        database_enum(FileRegistrationStatus, "file_registration_status"),
        nullable=False,
        default=FileRegistrationStatus.PENDING,
        server_default=FileRegistrationStatus.PENDING.value,
    )

    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    request_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    staging_key: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    original_filename: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    original_extension: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    declared_media_type: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    storage_backend: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
        default="local",
        server_default="local",
    )

    storage_key: Mapped[str | None] = mapped_column(
        String(1024),
        nullable=True,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    recovery_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    last_recovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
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
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )

    lease_owner: Mapped[str | None] = mapped_column(
        String(150),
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

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="registration_operations",
    )

    ingestion_batch: Mapped[IngestionBatch | None] = relationship(
        "IngestionBatch",
        back_populates="registration_operations",
        primaryjoin=lambda: (
            Base.metadata.tables["ingestion_batches"].c.id
            == foreign(Base.metadata.tables["file_registration_operations"].c.ingestion_batch_id)
        ),
        overlaps="registration_operations,project",
    )

    file_asset: Mapped[FileAsset | None] = relationship(
        "FileAsset",
        back_populates="registration_operation",
        uselist=False,
    )

    storage_write_intents: Mapped[list[StorageWriteIntent]] = relationship(
        "StorageWriteIntent",
        back_populates="registration_operation",
    )
