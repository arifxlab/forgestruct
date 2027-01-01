from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class WorkerProcess(Base):
    """A short-lived database-backed liveness record for one worker process."""

    __tablename__ = "worker_processes"
    __table_args__ = (
        CheckConstraint(
            "state IN ('starting', 'ready', 'stopping', 'stopped')",
            name="state_valid",
        ),
        CheckConstraint(
            "worker_type IN ('registration', 'processing')",
            name="worker_type_valid",
        ),
        Index(
            "ix_worker_processes_type_state_heartbeat",
            "worker_type",
            "state",
            "heartbeat_at",
        ),
        Index("ix_worker_processes_heartbeat_at", "heartbeat_at"),
    )

    worker_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    worker_type: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Whether the worker's volumes were above their reserves at the last heartbeat. Null if the
    # worker has not reported it. Only the worker can measure its own temporary volume.
    has_free_space: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
