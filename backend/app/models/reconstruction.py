from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    event,
    inspect,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapped, Mapper, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionStage,
    ReconstructionStrategy,
    database_enum,
)
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class ReconstructionProject(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A reconstruction session owned by an existing ForgeStruct project."""

    __tablename__ = "reconstruction_projects"

    __table_args__ = (
        CheckConstraint("length(trim(display_name)) > 0", name="display_name_not_blank"),
        Index("ix_reconstruction_projects_project_created", "project_id", "created_at"),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)


class ReconstructionJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable parent-workflow state for one immutable source-set snapshot."""

    __tablename__ = "reconstruction_jobs"

    __table_args__ = (
        CheckConstraint("source_count > 0", name="source_count_positive"),
        CheckConstraint("length(manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("recovery_count >= 0", name="recovery_count_non_negative"),
        CheckConstraint(
            "((status IN ('queued', 'running') AND outcome IS NULL) OR "
            "(status = 'succeeded' AND outcome IS NOT NULL "
            "AND outcome IN ('analysis_only', 'success', 'partial')) OR "
            "(status = 'failed' AND outcome IS NOT NULL AND outcome = 'failure') OR "
            "(status = 'canceled' AND outcome IS NOT NULL AND outcome = 'canceled'))",
            name="status_outcome_consistent",
        ),
        CheckConstraint(
            "(outcome <> 'analysis_only' OR reconstruction_mode = 'analysis_only') AND "
            "(reconstruction_mode <> 'analysis_only' OR "
            "outcome IS NULL OR outcome = 'analysis_only')",
            name="outcome_mode_valid",
        ),
        CheckConstraint(
            "outcome <> 'analysis_only' OR "
            "(analysis_report_id IS NOT NULL AND reconstruction_plan_id IS NOT NULL)",
            name="outcome_artifacts_required",
        ),
        Index("ix_reconstruction_jobs_session_created", "reconstruction_project_id", "created_at"),
        Index("ix_reconstruction_jobs_status_created", "status", "created_at"),
        ForeignKeyConstraint(
            ["id", "analysis_report_id"],
            ["analysis_reports.reconstruction_job_id", "analysis_reports.id"],
            name="fk_reconstruction_jobs_analysis_report_same_job",
            use_alter=True,
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["id", "reconstruction_plan_id"],
            ["reconstruction_plans.reconstruction_job_id", "reconstruction_plans.id"],
            name="fk_reconstruction_jobs_plan_same_job",
            use_alter=True,
            ondelete="RESTRICT",
        ),
    )

    reconstruction_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_projects.id", ondelete="RESTRICT"), nullable=False
    )
    strategy: Mapped[ReconstructionStrategy] = mapped_column(
        database_enum(ReconstructionStrategy, "reconstruction_strategy"), nullable=False
    )
    reconstruction_mode: Mapped[ReconstructionMode] = mapped_column(
        database_enum(ReconstructionMode, "reconstruction_mode"), nullable=False
    )
    status: Mapped[ReconstructionJobStatus] = mapped_column(
        database_enum(ReconstructionJobStatus, "reconstruction_job_status"),
        nullable=False,
        default=ReconstructionJobStatus.QUEUED,
        server_default=ReconstructionJobStatus.QUEUED.value,
    )
    outcome: Mapped[ReconstructionOutcome | None] = mapped_column(
        database_enum(ReconstructionOutcome, "reconstruction_outcome"), nullable=True
    )
    analysis_report_id: Mapped[UUID | None] = mapped_column(nullable=True)
    reconstruction_plan_id: Mapped[UUID | None] = mapped_column(nullable=True)
    current_stage: Mapped[ReconstructionStage | None] = mapped_column(
        database_enum(ReconstructionStage, "reconstruction_stage"), nullable=True
    )
    source_count: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    recovery_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    sources: Mapped[list[ReconstructionJobSource]] = relationship(
        "ReconstructionJobSource",
        back_populates="job",
        order_by="ReconstructionJobSource.source_path",
        passive_deletes=True,
    )
    checkpoints: Mapped[list[ReconstructionStageCheckpoint]] = relationship(
        "ReconstructionStageCheckpoint",
        back_populates="job",
        order_by="ReconstructionStageCheckpoint.created_at",
        passive_deletes=True,
    )
    stage_attempts: Mapped[list[ReconstructionStageAttempt]] = relationship(
        "ReconstructionStageAttempt",
        back_populates="job",
        order_by="ReconstructionStageAttempt.attempt_number",
        passive_deletes=True,
    )


class ReconstructionJobSource(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable registered-asset entry in a reconstruction job's source manifest."""

    __tablename__ = "reconstruction_job_sources"

    __table_args__ = (
        CheckConstraint("length(trim(role)) > 0", name="role_not_blank"),
        CheckConstraint("length(trim(source_path)) > 0", name="source_path_not_blank"),
        CheckConstraint("length(source_sha256) = 64", name="source_sha256_length_valid"),
        CheckConstraint("source_size_bytes >= 0", name="source_size_bytes_non_negative"),
        UniqueConstraint("reconstruction_job_id", "file_asset_id", name="job_asset_unique"),
        UniqueConstraint("reconstruction_job_id", "source_path", name="job_path_unique"),
        Index("ix_reconstruction_job_sources_file_asset", "file_asset_id"),
    )

    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="RESTRICT"), nullable=False
    )
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    job: Mapped[ReconstructionJob] = relationship("ReconstructionJob", back_populates="sources")


class ReconstructionStageCheckpoint(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable stage progress and current retry/recovery counters for a parent job."""

    __tablename__ = "reconstruction_stage_checkpoints"

    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_negative"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        CheckConstraint("recovery_count >= 0", name="recovery_count_non_negative"),
        CheckConstraint(
            "(status = 'pending' AND started_at IS NULL AND finished_at IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL AND finished_at IS NULL) OR "
            "(status IN ('succeeded', 'failed', 'skipped') AND finished_at IS NOT NULL)",
            name="time_state_valid",
        ),
        UniqueConstraint("reconstruction_job_id", "stage", name="job_stage_unique"),
        Index("ix_reconstruction_stage_checkpoints_status", "status"),
    )

    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    job: Mapped[ReconstructionJob] = relationship("ReconstructionJob", back_populates="checkpoints")
    stage: Mapped[ReconstructionStage] = mapped_column(
        database_enum(ReconstructionStage, "reconstruction_checkpoint_stage"), nullable=False
    )
    status: Mapped[ReconstructionCheckpointStatus] = mapped_column(
        database_enum(ReconstructionCheckpointStatus, "reconstruction_checkpoint_status"),
        nullable=False,
        default=ReconstructionCheckpointStatus.PENDING,
        server_default=ReconstructionCheckpointStatus.PENDING.value,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    recovery_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    checkpoint_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReconstructionStageAttempt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable error evidence for a failed stage attempt."""

    __tablename__ = "reconstruction_stage_attempts"

    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        UniqueConstraint(
            "reconstruction_job_id", "stage", "attempt_number", name="job_stage_attempt_unique"
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "stage"],
            [
                "reconstruction_stage_checkpoints.reconstruction_job_id",
                "reconstruction_stage_checkpoints.stage",
            ],
            name="fk_reconstruction_stage_attempts_checkpoint",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
    )

    reconstruction_job_id: Mapped[UUID] = mapped_column(nullable=False)
    stage: Mapped[ReconstructionStage] = mapped_column(
        database_enum(ReconstructionStage, "reconstruction_attempt_stage"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    error_code: Mapped[str] = mapped_column(String(100), nullable=False)
    error: Mapped[str] = mapped_column(String(2000), nullable=False)
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    job: Mapped[ReconstructionJob] = relationship(
        "ReconstructionJob", back_populates="stage_attempts"
    )


class AnalysisReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable persistence boundary for later deterministic/interpretive findings."""

    __tablename__ = "analysis_reports"

    __table_args__ = (
        CheckConstraint("revision > 0", name="revision_positive"),
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("length(content_sha256) = 64", name="content_sha256_length_valid"),
        CheckConstraint("payload_schema_version > 0", name="payload_schema_version_positive"),
        CheckConstraint("canonicalization_version > 0", name="canonicalization_version_positive"),
        CheckConstraint(
            "((revision = 1 AND parent_report_id IS NULL AND "
            "parent_report_revision IS NULL AND parent_report_sha256 IS NULL) OR "
            "(revision > 1 AND parent_report_id IS NOT NULL AND "
            "parent_report_revision IS NOT NULL AND parent_report_revision = 1 AND "
            "parent_report_sha256 IS NOT NULL))",
            name="parent_lineage_consistent",
        ),
        CheckConstraint(
            "parent_report_sha256 IS NULL OR length(parent_report_sha256) = 64",
            name="parent_report_sha256_length_valid",
        ),
        UniqueConstraint("reconstruction_job_id", "revision", name="report_job_revision_unique"),
        UniqueConstraint("reconstruction_job_id", "id", name="report_job_id_unique"),
        UniqueConstraint(
            "reconstruction_job_id",
            "id",
            "revision",
            "content_sha256",
            name="report_lineage_target_unique",
        ),
        ForeignKeyConstraint(
            [
                "reconstruction_job_id",
                "parent_report_id",
                "parent_report_revision",
                "parent_report_sha256",
            ],
            [
                "analysis_reports.reconstruction_job_id",
                "analysis_reports.id",
                "analysis_reports.revision",
                "analysis_reports.content_sha256",
            ],
            name="fk_analysis_reports_parent_lineage",
            ondelete="RESTRICT",
        ),
    )

    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    canonicalization_version: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_report_id: Mapped[UUID | None] = mapped_column(nullable=True)
    parent_report_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_report_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ReconstructionPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable persistence boundary for a report-backed reconstruction plan."""

    __tablename__ = "reconstruction_plans"

    __table_args__ = (
        CheckConstraint("revision > 0", name="revision_positive"),
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint(
            "length(analysis_report_sha256) = 64", name="analysis_report_sha256_length_valid"
        ),
        CheckConstraint("length(content_sha256) = 64", name="content_sha256_length_valid"),
        CheckConstraint("payload_schema_version > 0", name="payload_schema_version_positive"),
        CheckConstraint("canonicalization_version > 0", name="canonicalization_version_positive"),
        UniqueConstraint("reconstruction_job_id", "revision", name="plan_job_revision_unique"),
        UniqueConstraint("reconstruction_job_id", "id", name="plan_job_id_unique"),
        ForeignKeyConstraint(
            [
                "reconstruction_job_id",
                "analysis_report_id",
                "analysis_report_revision",
                "analysis_report_sha256",
            ],
            [
                "analysis_reports.reconstruction_job_id",
                "analysis_reports.id",
                "analysis_reports.revision",
                "analysis_reports.content_sha256",
            ],
            name="fk_reconstruction_plans_job_analysis_report",
            ondelete="RESTRICT",
        ),
    )

    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    analysis_report_id: Mapped[UUID] = mapped_column(nullable=False)
    analysis_report_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    canonicalization_version: Mapped[int] = mapped_column(Integer, nullable=False)
    strategy: Mapped[ReconstructionStrategy] = mapped_column(
        database_enum(ReconstructionStrategy, "reconstruction_plan_strategy"), nullable=False
    )


def _prevent_evidence_mutation(_mapper: Mapper[Any], _connection: Connection, _target: Any) -> None:
    raise ValueError("Reconstruction source and analysis evidence records are immutable.")


def _prevent_source_manifest_change(
    _mapper: Mapper[Any], _connection: Connection, target: ReconstructionJob
) -> None:
    state = inspect(target)
    if (
        state.attrs.manifest_sha256.history.has_changes()
        or state.attrs.source_count.history.has_changes()
    ):
        raise ValueError("A reconstruction job source manifest is immutable.")


for _evidence_model in (
    ReconstructionJobSource,
    AnalysisReport,
    ReconstructionPlan,
    ReconstructionStageAttempt,
):
    event.listen(_evidence_model, "before_update", _prevent_evidence_mutation)
    event.listen(_evidence_model, "before_delete", _prevent_evidence_mutation)

event.listen(ReconstructionJob, "before_update", _prevent_source_manifest_change)
