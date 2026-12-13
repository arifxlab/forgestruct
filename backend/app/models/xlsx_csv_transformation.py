from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.processing_operation import ProcessingOperation
    from backend.app.models.project import Project
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from backend.app.models.xlsx_extraction import XlsxExtractionWorksheet


class XlsxCsvTransformation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A durable request to transform a source file into a generated output."""

    __tablename__ = "xlsx_csv_transformations"

    __table_args__ = (
        CheckConstraint(
            "idempotency_key IS NULL OR length(trim(idempotency_key)) > 0",
            name="idempotency_key_not_blank",
        ),
        CheckConstraint(
            "output_file_asset_id IS NULL OR output_file_asset_id <> source_file_asset_id",
            name="output_asset_differs_from_source",
        ),
        UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_xlsx_csv_transformations_project_idempotency",
        ),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_xlsx_csv_transformations_processing_operation_id",
        ),
        UniqueConstraint(
            "output_file_asset_id",
            name="uq_xlsx_csv_transformations_output_file_asset_id",
        ),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    worksheet_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("xlsx_extraction_worksheets.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    processing_operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("processing_operations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    transformation_identifier: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="xlsx-to-csv",
    )
    transformation_options: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    output_file_asset_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("file_assets.id", ondelete="RESTRICT"),
        nullable=True,
    )

    source_file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        foreign_keys=[source_file_asset_id],
    )
    project: Mapped[Project] = relationship("Project")
    worksheet: Mapped[XlsxExtractionWorksheet | None] = relationship("XlsxExtractionWorksheet")
    processing_operation: Mapped[ProcessingOperation] = relationship("ProcessingOperation")
    output_file_asset: Mapped[FileAsset | None] = relationship(
        "FileAsset",
        foreign_keys=[output_file_asset_id],
    )
    storage_write_intents: Mapped[list[StorageWriteIntent]] = relationship(
        "StorageWriteIntent",
        back_populates="transformation",
    )
