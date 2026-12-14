from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import ExtractionProvenanceMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class XlsxExtraction(
    ExtractionProvenanceMixin,
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Workbook metadata extracted from one immutable XLSX asset."""

    __tablename__ = "xlsx_extractions"

    __table_args__ = (
        UniqueConstraint("file_asset_id", name="uq_xlsx_extractions_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_xlsx_extractions_processing_operation_id",
        ),
        CheckConstraint("date_system IN ('1900', '1904')", name="date_system_valid"),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "processing_operations.id",
            name="fk_xlsx_extractions_processing_operation_id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    creator: Mapped[str | None] = mapped_column(Text, nullable=True)
    workbook_created_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    workbook_modified_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    date_system: Mapped[str] = mapped_column(Text, nullable=False)

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="xlsx_extraction",
    )
    worksheets: Mapped[list[XlsxExtractionWorksheet]] = relationship(
        "XlsxExtractionWorksheet",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="XlsxExtractionWorksheet.ordinal",
    )


class XlsxExtractionWorksheet(UUIDPrimaryKeyMixin, Base):
    """Ordered worksheet metadata and observed used-range bounds."""

    __tablename__ = "xlsx_extraction_worksheets"

    __table_args__ = (
        CheckConstraint("ordinal >= 0", name="ordinal_non_negative"),
        CheckConstraint(
            "visibility IN ('visible', 'hidden', 'veryHidden')",
            name="visibility_valid",
        ),
        CheckConstraint(
            "(min_row IS NULL AND max_row IS NULL AND min_column IS NULL AND max_column IS NULL) "
            "OR (min_row > 0 AND max_row >= min_row AND min_column > 0 "
            "AND max_column >= min_column)",
            name="bounds_consistent",
        ),
        UniqueConstraint(
            "extraction_id",
            "ordinal",
            name="uq_xlsx_extraction_worksheets_extraction_ordinal",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("xlsx_extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(Text, nullable=False)
    min_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_column: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_column: Mapped[int | None] = mapped_column(Integer, nullable=True)

    extraction: Mapped[XlsxExtraction] = relationship(
        "XlsxExtraction",
        back_populates="worksheets",
    )
    cells: Mapped[list[XlsxExtractionCell]] = relationship(
        "XlsxExtractionCell",
        back_populates="worksheet",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="(XlsxExtractionCell.row_index, XlsxExtractionCell.column_index)",
    )


class XlsxExtractionCell(UUIDPrimaryKeyMixin, Base):
    """One non-empty or formula cell with an explicitly typed value."""

    __tablename__ = "xlsx_extraction_cells"

    __table_args__ = (
        CheckConstraint("row_index > 0", name="row_index_positive"),
        CheckConstraint("column_index > 0", name="column_index_positive"),
        CheckConstraint(
            "value_type IN ('string', 'number', 'boolean', 'error', 'date', 'datetime', "
            "'time', 'formula')",
            name="value_type_valid",
        ),
        CheckConstraint(
            "(value_type = 'formula' AND value IS NULL) "
            "OR (value_type <> 'formula' AND formula IS NULL AND value IS NOT NULL)",
            name="formula_value_consistent",
        ),
        CheckConstraint(
            "(cached_value_type IS NULL AND cached_value IS NULL) "
            "OR (value_type = 'formula' AND cached_value_type IS NOT NULL "
            "AND cached_value IS NOT NULL)",
            name="cached_value_consistent",
        ),
        UniqueConstraint(
            "worksheet_id",
            "row_index",
            "column_index",
            name="uq_xlsx_extraction_cells_worksheet_coordinate",
        ),
    )

    worksheet_id: Mapped[UUID] = mapped_column(
        ForeignKey("xlsx_extraction_worksheets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    column_index: Mapped[int] = mapped_column(Integer, nullable=False)
    coordinate: Mapped[str] = mapped_column(Text, nullable=False)
    value_type: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[Any | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    formula: Mapped[str | None] = mapped_column(Text, nullable=True)
    cached_value_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    cached_value: Mapped[Any | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    worksheet: Mapped[XlsxExtractionWorksheet] = relationship(
        "XlsxExtractionWorksheet",
        back_populates="cells",
    )
