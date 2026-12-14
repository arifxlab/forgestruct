from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import ExtractionProvenanceMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class TxtExtraction(
    ExtractionProvenanceMixin,
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Shared metadata and line count for one text-file extraction."""

    __tablename__ = "txt_extractions"

    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint("line_count >= 0", name="line_count_non_negative"),
        CheckConstraint("character_count >= 0", name="character_count_non_negative"),
        UniqueConstraint("file_asset_id", name="uq_txt_extractions_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_txt_extractions_processing_operation_id",
        ),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "processing_operations.id",
            name="fk_txt_extractions_processing_operation_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    encoding: Mapped[str] = mapped_column(Text, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    character_count: Mapped[int] = mapped_column(Integer, nullable=False)

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="txt_extraction",
    )
    lines: Mapped[list[TxtExtractionLine]] = relationship(
        "TxtExtractionLine",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TxtExtractionLine.sequence_number",
    )


class TxtExtractionLine(UUIDPrimaryKeyMixin, Base):
    """One ordered line in extracted plain-text content."""

    __tablename__ = "txt_extraction_lines"

    __table_args__ = (
        CheckConstraint("sequence_number > 0", name="sequence_number_positive"),
        UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_txt_extraction_lines_extraction_sequence",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("txt_extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    extraction: Mapped[TxtExtraction] = relationship(
        "TxtExtraction",
        back_populates="lines",
    )
