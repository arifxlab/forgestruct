from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import ExtractionProvenanceMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class PdfExtraction(
    ExtractionProvenanceMixin,
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Persisted PDF metadata and extraction summary for a file asset."""

    __tablename__ = "pdf_extractions"

    __table_args__ = (
        CheckConstraint(
            "page_count >= 0",
            name="page_count_non_negative",
        ),
        UniqueConstraint(
            "file_asset_id",
            name="uq_pdf_extractions_file_asset_id",
        ),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_pdf_extractions_processing_operation_id",
        ),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "processing_operations.id",
            name="fk_pdf_extractions_processing_operation_id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )

    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    creator: Mapped[str | None] = mapped_column(Text, nullable=True)
    producer: Mapped[str | None] = mapped_column(Text, nullable=True)

    page_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="pdf_extraction",
    )

    pages: Mapped[list[PdfExtractionPage]] = relationship(
        "PdfExtractionPage",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="PdfExtractionPage.page_number",
    )


class PdfExtractionPage(UUIDPrimaryKeyMixin, Base):
    """Extracted text belonging to one page of a PDF document."""

    __tablename__ = "pdf_extraction_pages"

    __table_args__ = (
        CheckConstraint(
            "page_number >= 1",
            name="page_number_positive",
        ),
        UniqueConstraint(
            "extraction_id",
            "page_number",
            name="uq_pdf_extraction_pages_extraction_page",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("pdf_extractions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    page_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    extraction: Mapped[PdfExtraction] = relationship(
        "PdfExtraction",
        back_populates="pages",
    )
