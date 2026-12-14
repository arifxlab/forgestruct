from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import ExtractionProvenanceMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class DocxExtraction(
    ExtractionProvenanceMixin,
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Persisted DOCX core properties and ordered document blocks."""

    __tablename__ = "docx_extractions"

    __table_args__ = (
        UniqueConstraint("file_asset_id", name="uq_docx_extractions_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_docx_extractions_processing_operation_id",
        ),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "processing_operations.id",
            name="fk_docx_extractions_processing_operation_id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )

    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    identifier: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_modified_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_printed: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_created_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_modified_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[str | None] = mapped_column(Text, nullable=True)

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="docx_extraction",
    )

    blocks: Mapped[list[DocxExtractionBlock]] = relationship(
        "DocxExtractionBlock",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocxExtractionBlock.sequence_number",
    )


class DocxExtractionBlock(UUIDPrimaryKeyMixin, Base):
    """One ordered paragraph, heading, or table from a DOCX body."""

    __tablename__ = "docx_extraction_blocks"

    __table_args__ = (
        CheckConstraint("sequence_number >= 0", name="sequence_number_non_negative"),
        CheckConstraint(
            "block_type IN ('paragraph', 'heading', 'table')",
            name="block_type_valid",
        ),
        UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_docx_extraction_blocks_extraction_sequence",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("docx_extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(Text, nullable=False)
    style: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    table_data: Mapped[list[list[str]] | None] = mapped_column(JSON, nullable=True)

    extraction: Mapped[DocxExtraction] = relationship(
        "DocxExtraction",
        back_populates="blocks",
    )
