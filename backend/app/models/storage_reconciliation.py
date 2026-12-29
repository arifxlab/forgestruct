from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.enums import (
    StorageFindingKind,
    StorageWriteIntentObjectKind,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class StorageReconciliationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The recorded result of one comparison between the database and the storage volumes."""

    __tablename__ = "storage_reconciliation_runs"

    __table_args__ = (Index("ix_storage_reconciliation_runs_finished_at", "finished_at"),)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recognized_objects: Mapped[int] = mapped_column(Integer, nullable=False)
    orphans_recorded: Mapped[int] = mapped_column(Integer, nullable=False)
    orphans_purged: Mapped[int] = mapped_column(Integer, nullable=False)
    cleanup_failures: Mapped[int] = mapped_column(Integer, nullable=False)
    missing_objects: Mapped[int] = mapped_column(Integer, nullable=False)
    unclassified_paths: Mapped[int] = mapped_column(Integer, nullable=False)


class StorageObjectFinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A storage problem that a person must judge; reconciliation never repairs it by itself."""

    __tablename__ = "storage_object_findings"

    __table_args__ = (
        CheckConstraint("occurrence_count > 0", name="occurrence_count_positive"),
        UniqueConstraint(
            "kind",
            "backend",
            "object_kind",
            "object_key",
            name="uq_storage_object_findings_identity",
        ),
        Index("ix_storage_object_findings_resolved_at", "resolved_at"),
    )

    kind: Mapped[StorageFindingKind] = mapped_column(
        database_enum(StorageFindingKind, "storage_finding_kind"), nullable=False
    )
    backend: Mapped[str] = mapped_column(String(30), nullable=False)
    object_kind: Mapped[StorageWriteIntentObjectKind] = mapped_column(
        database_enum(StorageWriteIntentObjectKind, "storage_finding_object_kind"), nullable=False
    )
    object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    # Kept without foreign keys, so a finding never blocks the deletion that resolves it.
    project_id: Mapped[UUID | None] = mapped_column(nullable=True)
    file_asset_id: Mapped[UUID | None] = mapped_column(nullable=True)
    registration_operation_id: Mapped[UUID | None] = mapped_column(nullable=True)
    first_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
