from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.enums import MalwareScanStatus, database_enum


class UUIDPrimaryKeyMixin:
    """Provide application-generated UUID primary keys."""

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )


class TimestampMixin:
    """Provide timezone-aware creation and modification timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=func.now(),
        server_default=func.now(),
    )


class ExtractionProvenanceMixin:
    """Shared source-integrity and extractor-version metadata for results."""

    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extractor_version: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="legacy",
        server_default="legacy",
    )


class FileInspectionMixin:
    """What the content itself showed: its real format and the malware verdict.

    A null format means that the file was never inspected, which differs from "unknown".
    """

    relative_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    detected_format: Mapped[str | None] = mapped_column(String(30), nullable=True)
    detected_media_type: Mapped[str | None] = mapped_column(String(150), nullable=True)
    file_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    extension_mismatch: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    scan_status: Mapped[MalwareScanStatus] = mapped_column(
        database_enum(MalwareScanStatus, "malware_scan_status"),
        nullable=False,
        default=MalwareScanStatus.NOT_SCANNED,
        server_default=MalwareScanStatus.NOT_SCANNED.value,
    )
    scan_engine: Mapped[str | None] = mapped_column(String(150), nullable=True)
    scan_signature: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
