from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class AIAnalysis(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Validated AI result and selected-source provenance for one durable operation."""

    __tablename__ = "ai_analyses"
    __table_args__ = (
        CheckConstraint(
            "analysis_type IN ('file_intelligence', 'project_intelligence', 'reconstruction_plan')",
            name="analysis_type_valid",
        ),
        CheckConstraint("length(request_fingerprint) = 64", name="fingerprint_length_valid"),
        CheckConstraint(
            "context_sha256 IS NULL OR length(context_sha256) = 64",
            name="context_sha256_length_valid",
        ),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_ai_analyses_processing_operation_id",
        ),
        UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_ai_analyses_project_idempotency",
        ),
        Index("ix_ai_analyses_project_created_at", "project_id", "created_at"),
        Index("ix_ai_analyses_sources_gin", "sources", postgresql_using="gin"),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("processing_operations.id", ondelete="CASCADE"),
        nullable=False,
    )
    analysis_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    context_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
