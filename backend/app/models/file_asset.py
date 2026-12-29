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
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import FileAssetStatus, database_enum
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.mixins import FileInspectionMixin, TimestampMixin, UUIDPrimaryKeyMixin
from backend.app.models.project import Project

if TYPE_CHECKING:
    from backend.app.models.csv_extraction import CsvExtraction
    from backend.app.models.docx_extraction import DocxExtraction
    from backend.app.models.file_registration_operation import (
        FileRegistrationOperation,
    )
    from backend.app.models.pdf_extraction import PdfExtraction
    from backend.app.models.processing_operation import ProcessingOperation
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from backend.app.models.txt_extraction import TxtExtraction
    from backend.app.models.xlsx_extraction import XlsxExtraction


class FileAsset(UUIDPrimaryKeyMixin, TimestampMixin, FileInspectionMixin, Base):
    """A logical file registered within a ForgeStruct project."""

    __tablename__ = "file_assets"

    __table_args__ = (
        CheckConstraint(
            "status = 'deleted' OR length(trim(original_filename)) > 0",
            name="original_filename_not_blank",
        ),
        CheckConstraint(
            "size_bytes >= 0",
            name="size_bytes_non_negative",
        ),
        CheckConstraint(
            "status = 'deleted' OR length(sha256) = 64",
            name="sha256_length_valid",
        ),
        CheckConstraint(
            "status = 'deleted' OR length(trim(storage_key)) > 0",
            name="storage_key_not_blank",
        ),
        CheckConstraint(
            "(status = 'deleted' AND deleted_at IS NOT NULL "
            "AND deletion_operation_id IS NOT NULL AND original_filename IS NULL "
            "AND original_extension IS NULL AND declared_media_type IS NULL "
            "AND sha256 IS NULL AND storage_backend IS NULL AND storage_key IS NULL "
            "AND size_bytes = 0 AND ingestion_batch_id IS NULL "
            "AND registration_operation_id IS NULL) OR "
            "(status <> 'deleted' AND deleted_at IS NULL AND deletion_operation_id IS NULL "
            "AND original_filename IS NOT NULL AND sha256 IS NOT NULL "
            "AND storage_backend IS NOT NULL AND storage_key IS NOT NULL)",
            name="deleted_metadata_consistent",
        ),
        CheckConstraint(
            "status <> 'deleted' OR (relative_path IS NULL AND detected_format IS NULL "
            "AND detected_media_type IS NULL AND file_category IS NULL "
            "AND extension_mismatch IS NULL AND scan_status = 'not_scanned' "
            "AND scan_engine IS NULL AND scan_signature IS NULL AND scanned_at IS NULL)",
            name="deleted_inspection_cleared",
        ),
        CheckConstraint(
            "scan_status <> 'infected' OR status = 'quarantined'",
            name="infected_is_quarantined",
        ),
        UniqueConstraint(
            "storage_backend",
            "storage_key",
            name="uq_file_assets_storage_location",
        ),
        UniqueConstraint(
            "registration_operation_id",
            name="uq_file_assets_registration_operation_id",
        ),
        ForeignKeyConstraint(
            ["project_id", "ingestion_batch_id"],
            ["ingestion_batches.project_id", "ingestion_batches.id"],
            name="fk_file_assets_batch_project_consistency",
            ondelete="RESTRICT",
        ),
        Index("ix_file_assets_sha256", "sha256"),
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

    registration_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "file_registration_operations.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    deletion_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "processing_operations.id",
            name="fk_file_assets_deletion_operation_id_processing_operations",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
        index=True,
    )

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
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

    status: Mapped[FileAssetStatus] = mapped_column(
        database_enum(FileAssetStatus, "file_asset_status"),
        nullable=False,
        default=FileAssetStatus.REGISTERED,
        server_default=FileAssetStatus.REGISTERED.value,
    )

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="file_assets",
    )

    ingestion_batch: Mapped[IngestionBatch | None] = relationship(
        "IngestionBatch",
        back_populates="file_assets",
        primaryjoin=lambda: IngestionBatch.id == foreign(FileAsset.ingestion_batch_id),
        overlaps="file_assets,project",
    )

    registration_operation: Mapped[FileRegistrationOperation | None] = relationship(
        "FileRegistrationOperation",
        back_populates="file_asset",
    )

    pdf_extraction: Mapped[PdfExtraction | None] = relationship(
        "PdfExtraction",
        back_populates="file_asset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    docx_extraction: Mapped[DocxExtraction | None] = relationship(
        "DocxExtraction",
        back_populates="file_asset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    xlsx_extraction: Mapped[XlsxExtraction | None] = relationship(
        "XlsxExtraction",
        back_populates="file_asset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    csv_extraction: Mapped[CsvExtraction | None] = relationship(
        "CsvExtraction",
        back_populates="file_asset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    txt_extraction: Mapped[TxtExtraction | None] = relationship(
        "TxtExtraction",
        back_populates="file_asset",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    processing_operations: Mapped[list[ProcessingOperation]] = relationship(
        "ProcessingOperation",
        back_populates="file_asset",
        foreign_keys="ProcessingOperation.file_asset_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    storage_write_intents: Mapped[list[StorageWriteIntent]] = relationship(
        "StorageWriteIntent",
        back_populates="file_asset",
    )
