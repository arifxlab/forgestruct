from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ProjectInventory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Deterministic file inventory linked to its registered source and operation."""

    __tablename__ = "project_inventories"

    __table_args__ = (
        CheckConstraint("length(source_sha256) = 64", name="source_sha256_length_valid"),
        CheckConstraint("length(inventory_sha256) = 64", name="inventory_sha256_length_valid"),
        CheckConstraint("source_format IN ('file', 'zip')", name="source_format_valid"),
        CheckConstraint("file_count >= 0", name="file_count_non_negative"),
        CheckConstraint("total_bytes >= 0", name="total_bytes_non_negative"),
        UniqueConstraint("file_asset_id", name="uq_project_inventories_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_project_inventories_processing_operation_id",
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
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    inventory_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    entries: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)
