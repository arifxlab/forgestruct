from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import ExtractionProvenanceMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class CsvExtraction(
    ExtractionProvenanceMixin,
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Metadata for one atomically persisted CSV extraction."""

    __tablename__ = "csv_extractions"

    __table_args__ = (
        CheckConstraint("row_count >= 0", name="row_count_non_negative"),
        CheckConstraint("column_count >= 0", name="column_count_non_negative"),
        CheckConstraint("length(encoding) > 0", name="encoding_not_empty"),
        CheckConstraint("length(delimiter) = 1", name="delimiter_single_character"),
        UniqueConstraint("file_asset_id", name="uq_csv_extractions_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_csv_extractions_processing_operation_id",
        ),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("processing_operations.id", ondelete="CASCADE"),
        nullable=False,
    )
    encoding: Mapped[str] = mapped_column(String(32), nullable=False)
    delimiter: Mapped[str] = mapped_column(String(1), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="csv_extraction",
    )
    rows: Mapped[list[CsvExtractionRow]] = relationship(
        "CsvExtractionRow",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CsvExtractionRow.sequence_number",
    )


class CsvExtractionRow(UUIDPrimaryKeyMixin, Base):
    """One ordered CSV record with its parsed cells retained as strings."""

    __tablename__ = "csv_extraction_rows"

    __table_args__ = (
        CheckConstraint("sequence_number > 0", name="sequence_number_positive"),
        UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_csv_extraction_rows_extraction_sequence",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("csv_extractions.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    cells: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    extraction: Mapped[CsvExtraction] = relationship(
        "CsvExtraction",
        back_populates="rows",
    )
