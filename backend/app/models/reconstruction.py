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
    false,
    inspect,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Mapped, Mapper, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    ModernizationOutcome,
    ModernizationRunStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionRepairStatus,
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
        UniqueConstraint("id", "project_id", name="id_project_lineage_unique"),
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
        UniqueConstraint("id", "reconstruction_project_id", name="id_session_lineage_unique"),
        UniqueConstraint("id", "manifest_sha256", name="id_manifest_lineage_unique"),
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
    ai_repair_enabled: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=false()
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
        UniqueConstraint(
            "reconstruction_job_id",
            "id",
            "revision",
            "content_sha256",
            name="plan_lineage_target_unique",
        ),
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


class GeneratedProjectRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable archive and manifest published from one pinned workflow attempt."""

    __tablename__ = "generated_project_revisions"

    __table_args__ = (
        CheckConstraint("revision_number > 0", name="revision_number_positive"),
        CheckConstraint("generation_attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint(
            "repair_attempt_number IS NULL OR repair_attempt_number > 0",
            name="repair_attempt_number_positive",
        ),
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("length(analysis_report_sha256) = 64", name="report_sha256_length_valid"),
        CheckConstraint("length(reconstruction_plan_sha256) = 64", name="plan_sha256_length_valid"),
        CheckConstraint("length(archive_sha256) = 64", name="archive_sha256_length_valid"),
        CheckConstraint(
            "length(file_manifest_sha256) = 64", name="file_manifest_sha256_length_valid"
        ),
        CheckConstraint("archive_size_bytes > 0", name="archive_size_positive"),
        CheckConstraint("manifest_size_bytes > 0", name="manifest_size_positive"),
        CheckConstraint("outcome IN ('success', 'partial')", name="outcome_eligible"),
        CheckConstraint("length(trim(generator_version)) > 0", name="generator_version_not_blank"),
        CheckConstraint(
            "revision_number = 1 OR supersedes_revision_id IS NOT NULL",
            name="revision_supersedes_required",
        ),
        UniqueConstraint("reconstruction_job_id", "revision_number", name="job_revision_unique"),
        UniqueConstraint(
            "reconstruction_job_id",
            "id",
            "archive_sha256",
            "file_manifest_sha256",
            name="revision_artifact_lineage_unique",
        ),
        CheckConstraint(
            "archive_write_intent_id <> manifest_write_intent_id",
            name="storage_intents_distinct",
        ),
        UniqueConstraint("reconstruction_job_id", "id", name="job_id_unique"),
        Index("ix_generated_project_revisions_parent_project_id", "parent_project_id"),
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
            name="fk_generated_revision_exact_report",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "reconstruction_job_id",
                "reconstruction_plan_id",
                "reconstruction_plan_revision",
                "reconstruction_plan_sha256",
            ],
            [
                "reconstruction_plans.reconstruction_job_id",
                "reconstruction_plans.id",
                "reconstruction_plans.revision",
                "reconstruction_plans.content_sha256",
            ],
            name="fk_generated_revision_exact_plan",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "supersedes_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name="fk_generated_revision_supersedes_same_job",
            ondelete="RESTRICT",
        ),
    )

    parent_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    repair_attempt_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supersedes_revision_id: Mapped[UUID | None] = mapped_column(nullable=True)
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_report_id: Mapped[UUID] = mapped_column(nullable=False)
    analysis_report_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reconstruction_plan_id: Mapped[UUID] = mapped_column(nullable=False)
    reconstruction_plan_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    reconstruction_plan_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    generator_version: Mapped[str] = mapped_column(String(100), nullable=False)
    toolchain_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    file_manifest: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    file_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    archive_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    archive_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    manifest_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    archive_write_intent_id: Mapped[UUID] = mapped_column(
        ForeignKey("storage_write_intents.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    manifest_write_intent_id: Mapped[UUID] = mapped_column(
        ForeignKey("storage_write_intents.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    outcome: Mapped[ReconstructionOutcome] = mapped_column(
        database_enum(ReconstructionOutcome, "generated_project_outcome"), nullable=False
    )
    limitation_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class GeneratedProjectValidationResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable evidence for one mandatory isolated validation profile."""

    __tablename__ = "generated_project_validation_results"

    __table_args__ = (
        CheckConstraint("validation_attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("length(archive_sha256) = 64", name="archive_sha256_length_valid"),
        CheckConstraint("length(input_sha256) = 64", name="input_sha256_length_valid"),
        CheckConstraint("status IN ('succeeded', 'failed', 'canceled')", name="status_valid"),
        CheckConstraint("length(trim(profile_version)) > 0", name="profile_version_not_blank"),
        CheckConstraint("length(trim(runtime_version)) > 0", name="runtime_version_not_blank"),
        CheckConstraint(
            "profile IN ('generated_project_security', 'generated_project_typecheck', "
            "'generated_project_build')",
            name="profile_valid",
        ),
        UniqueConstraint(
            "generated_project_revision_id",
            "profile",
            "validation_attempt_number",
            name="revision_profile_attempt_unique",
        ),
        UniqueConstraint("execution_id", name="execution_id_unique"),
        Index("ix_generated_project_validation_results_parent_project_id", "parent_project_id"),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "generated_project_revision_id"],
            [
                "generated_project_revisions.reconstruction_job_id",
                "generated_project_revisions.id",
            ],
            name="fk_generated_validation_revision_same_job",
            ondelete="RESTRICT",
        ),
    )

    parent_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    generated_project_revision_id: Mapped[UUID] = mapped_column(nullable=False)
    validation_attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_id: Mapped[UUID] = mapped_column(nullable=False)
    profile: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_version: Mapped[str] = mapped_column(String(64), nullable=False)
    runtime_version: Mapped[str] = mapped_column(String(128), nullable=False)
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    archive_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cleanup_succeeded: Mapped[bool] = mapped_column(nullable=False)
    diagnostics: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class ReconstructionRepairAttempt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable record of an approved repair or an explicit no-repair decision."""

    __tablename__ = "reconstruction_repair_attempts"

    __table_args__ = (
        CheckConstraint("attempt_number > 0", name="attempt_number_positive"),
        CheckConstraint("status IN ('applied', 'skipped', 'failed')", name="status_valid"),
        CheckConstraint(
            "status <> 'applied' OR resulting_revision_id IS NOT NULL",
            name="applied_revision_required",
        ),
        CheckConstraint("length(trim(reason_code)) > 0", name="reason_code_not_blank"),
        UniqueConstraint("reconstruction_job_id", "attempt_number", name="job_attempt_unique"),
        Index("ix_reconstruction_repair_attempts_parent_project_id", "parent_project_id"),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "source_revision_id"],
            [
                "generated_project_revisions.reconstruction_job_id",
                "generated_project_revisions.id",
            ],
            name="fk_repair_source_revision_same_job",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "resulting_revision_id"],
            [
                "generated_project_revisions.reconstruction_job_id",
                "generated_project_revisions.id",
            ],
            name="fk_repair_result_revision_same_job",
            ondelete="RESTRICT",
        ),
    )

    parent_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    source_revision_id: Mapped[UUID] = mapped_column(nullable=False)
    resulting_revision_id: Mapped[UUID | None] = mapped_column(nullable=True)
    status: Mapped[ReconstructionRepairStatus] = mapped_column(
        database_enum(ReconstructionRepairStatus, "reconstruction_repair_status"),
        nullable=False,
    )
    reason_code: Mapped[str] = mapped_column(String(100), nullable=False)
    triggering_findings: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class OutputPackage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable project-scoped package containing one eligible generated revision."""

    __tablename__ = "output_packages"

    __table_args__ = (
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("length(analysis_report_sha256) = 64", name="report_sha256_length_valid"),
        CheckConstraint("length(reconstruction_plan_sha256) = 64", name="plan_sha256_length_valid"),
        CheckConstraint(
            "length(package_manifest_sha256) = 64", name="package_manifest_sha256_length_valid"
        ),
        CheckConstraint("length(package_sha256) = 64", name="package_sha256_length_valid"),
        CheckConstraint("package_size_bytes > 0", name="package_size_positive"),
        CheckConstraint("package_manifest_size_bytes > 0", name="package_manifest_size_positive"),
        CheckConstraint("outcome IN ('success', 'partial')", name="outcome_eligible"),
        CheckConstraint("length(trim(package_version)) > 0", name="package_version_not_blank"),
        UniqueConstraint("generated_project_revision_id", name="revision_package_unique"),
        UniqueConstraint("package_write_intent_id", name="package_write_intent_unique"),
        Index("ix_output_packages_parent_project_id", "parent_project_id"),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "generated_project_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name="fk_output_package_revision_same_job",
            ondelete="RESTRICT",
        ),
    )

    parent_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    reconstruction_job_id: Mapped[UUID] = mapped_column(
        ForeignKey("reconstruction_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    generated_project_revision_id: Mapped[UUID] = mapped_column(nullable=False)
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_report_id: Mapped[UUID] = mapped_column(nullable=False)
    analysis_report_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reconstruction_plan_id: Mapped[UUID] = mapped_column(nullable=False)
    reconstruction_plan_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    reconstruction_plan_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    package_version: Mapped[str] = mapped_column(String(64), nullable=False)
    toolchain_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    package_manifest: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    package_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    package_manifest_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    package_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    package_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    package_write_intent_id: Mapped[UUID] = mapped_column(
        ForeignKey("storage_write_intents.id", ondelete="RESTRICT"), nullable=False
    )
    validation_result_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    mandatory_profile_versions: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    outcome: Mapped[ReconstructionOutcome] = mapped_column(
        database_enum(ReconstructionOutcome, "output_package_outcome"), nullable=False
    )
    limitation_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class ModernizationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable input lineage and mutable lifecycle for one child modernization analysis."""

    __tablename__ = "modernization_runs"

    __table_args__ = (
        CheckConstraint("length(source_manifest_sha256) = 64", name="manifest_sha256_length_valid"),
        CheckConstraint("length(input_archive_sha256) = 64", name="archive_sha256_length_valid"),
        CheckConstraint(
            "length(input_file_manifest_sha256) = 64",
            name="file_manifest_sha256_length_valid",
        ),
        CheckConstraint("length(analysis_report_sha256) = 64", name="report_sha256_length_valid"),
        CheckConstraint("length(reconstruction_plan_sha256) = 64", name="plan_sha256_length_valid"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_negative"),
        CheckConstraint(
            "((status IN ('queued', 'running') AND outcome IS NULL) OR "
            "(status = 'succeeded' AND outcome = 'analysis_only') OR "
            "(status = 'failed' AND outcome = 'failure') OR "
            "(status = 'canceled' AND outcome = 'canceled'))",
            name="status_outcome_consistent",
        ),
        CheckConstraint(
            "input_outcome <> 'partial' OR partial_baseline_acknowledged = true",
            name="partial_baseline_acknowledged",
        ),
        CheckConstraint(
            "input_outcome IN ('success', 'partial')",
            name="input_outcome_valid",
        ),
        UniqueConstraint(
            "id",
            "parent_project_id",
            "reconstruction_job_id",
            name="run_owner_lineage_unique",
        ),
        Index("ix_modernization_runs_project_created", "parent_project_id", "created_at"),
        Index("ix_modernization_runs_job_created", "reconstruction_job_id", "created_at"),
        ForeignKeyConstraint(
            ["reconstruction_project_id", "parent_project_id"],
            ["reconstruction_projects.id", "reconstruction_projects.project_id"],
            name="fk_modernization_run_session_project",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "reconstruction_project_id"],
            ["reconstruction_jobs.id", "reconstruction_jobs.reconstruction_project_id"],
            name="fk_modernization_run_job_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["reconstruction_job_id", "source_manifest_sha256"],
            ["reconstruction_jobs.id", "reconstruction_jobs.manifest_sha256"],
            name="fk_modernization_run_source_manifest",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "reconstruction_job_id",
                "input_revision_id",
                "input_archive_sha256",
                "input_file_manifest_sha256",
            ],
            [
                "generated_project_revisions.reconstruction_job_id",
                "generated_project_revisions.id",
                "generated_project_revisions.archive_sha256",
                "generated_project_revisions.file_manifest_sha256",
            ],
            name="fk_modernization_run_exact_input_revision",
            ondelete="RESTRICT",
        ),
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
            name="fk_modernization_run_exact_report",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "reconstruction_job_id",
                "reconstruction_plan_id",
                "reconstruction_plan_revision",
                "reconstruction_plan_sha256",
            ],
            [
                "reconstruction_plans.reconstruction_job_id",
                "reconstruction_plans.id",
                "reconstruction_plans.revision",
                "reconstruction_plans.content_sha256",
            ],
            name="fk_modernization_run_exact_reconstruction_plan",
            ondelete="RESTRICT",
        ),
    )

    parent_project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    reconstruction_project_id: Mapped[UUID] = mapped_column(nullable=False)
    reconstruction_job_id: Mapped[UUID] = mapped_column(nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    input_revision_id: Mapped[UUID] = mapped_column(nullable=False)
    input_archive_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    input_file_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_report_id: Mapped[UUID] = mapped_column(nullable=False)
    analysis_report_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reconstruction_plan_id: Mapped[UUID] = mapped_column(nullable=False)
    reconstruction_plan_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    reconstruction_plan_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    input_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    partial_baseline_acknowledged: Mapped[bool] = mapped_column(nullable=False, default=False)
    acknowledged_limitation_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    status: Mapped[ModernizationRunStatus] = mapped_column(
        database_enum(ModernizationRunStatus, "modernization_run_status"),
        nullable=False,
        default=ModernizationRunStatus.QUEUED,
        server_default=ModernizationRunStatus.QUEUED.value,
    )
    outcome: Mapped[ModernizationOutcome | None] = mapped_column(
        database_enum(ModernizationOutcome, "modernization_outcome"), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class ModernizationPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only canonical analysis and recommendations for one pinned modernization run."""

    __tablename__ = "modernization_plans"

    __table_args__ = (
        CheckConstraint("revision > 0", name="revision_positive"),
        CheckConstraint("length(content_sha256) = 64", name="content_sha256_length_valid"),
        CheckConstraint("payload_schema_version > 0", name="payload_schema_version_positive"),
        CheckConstraint("canonicalization_version > 0", name="canonicalization_version_positive"),
        CheckConstraint("length(trim(analyzer_version)) > 0", name="analyzer_version_not_blank"),
        UniqueConstraint("modernization_run_id", "revision", name="run_revision_unique"),
        UniqueConstraint("modernization_run_id", "id", name="run_id_unique"),
        UniqueConstraint(
            "modernization_run_id",
            "id",
            "revision",
            "content_sha256",
            name="modernization_plan_lineage_target_unique",
        ),
        Index("ix_modernization_plans_run_created", "modernization_run_id", "created_at"),
        ForeignKeyConstraint(
            ["modernization_run_id"],
            ["modernization_runs.id"],
            name="fk_modernization_plan_run",
            ondelete="RESTRICT",
        ),
    )

    modernization_run_id: Mapped[UUID] = mapped_column(nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    canonicalization_version: Mapped[int] = mapped_column(Integer, nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(100), nullable=False)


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
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ReconstructionRepairAttempt,
    OutputPackage,
    ModernizationPlan,
):
    event.listen(_evidence_model, "before_update", _prevent_evidence_mutation)
    event.listen(_evidence_model, "before_delete", _prevent_evidence_mutation)

event.listen(ReconstructionJob, "before_update", _prevent_source_manifest_change)


def _prevent_modernization_lineage_change(
    _mapper: Mapper[Any], _connection: Connection, target: ModernizationRun
) -> None:
    state = inspect(target)
    immutable_fields = (
        "parent_project_id",
        "reconstruction_project_id",
        "reconstruction_job_id",
        "created_by_user_id",
        "input_revision_id",
        "input_archive_sha256",
        "input_file_manifest_sha256",
        "source_manifest_sha256",
        "analysis_report_id",
        "analysis_report_revision",
        "analysis_report_sha256",
        "reconstruction_plan_id",
        "reconstruction_plan_revision",
        "reconstruction_plan_sha256",
        "input_outcome",
        "partial_baseline_acknowledged",
        "acknowledged_limitation_codes",
    )
    if any(state.attrs[field].history.has_changes() for field in immutable_fields):
        raise ValueError("Modernization input lineage and approvals are immutable.")
    status_history = state.attrs.status.history
    if status_history.has_changes() and status_history.deleted:
        previous_status = status_history.deleted[0]
        next_status = target.status
        if previous_status in {
            ModernizationRunStatus.SUCCEEDED,
            ModernizationRunStatus.FAILED,
            ModernizationRunStatus.CANCELED,
        }:
            raise ValueError("A terminal modernization run is immutable.")
        allowed_transitions = {
            ModernizationRunStatus.QUEUED: {
                ModernizationRunStatus.RUNNING,
                ModernizationRunStatus.FAILED,
                ModernizationRunStatus.CANCELED,
            },
            ModernizationRunStatus.RUNNING: {
                ModernizationRunStatus.SUCCEEDED,
                ModernizationRunStatus.FAILED,
                ModernizationRunStatus.CANCELED,
            },
        }
        if next_status not in allowed_transitions.get(previous_status, set()):
            raise ValueError("The modernization run status transition is not allowed.")
        if (
            next_status
            in {
                ModernizationRunStatus.SUCCEEDED,
                ModernizationRunStatus.FAILED,
                ModernizationRunStatus.CANCELED,
            }
            and state.attrs.attempt_count.history.has_changes()
        ):
            raise ValueError("A terminal modernization run cannot change its attempt count.")
    elif target.status in {
        ModernizationRunStatus.SUCCEEDED,
        ModernizationRunStatus.FAILED,
        ModernizationRunStatus.CANCELED,
    } and any(
        state.attrs[field].history.has_changes()
        for field in ("outcome", "attempt_count", "last_error_code", "last_error")
    ):
        raise ValueError("A terminal modernization run's lifecycle evidence is immutable.")


event.listen(ModernizationRun, "before_update", _prevent_modernization_lineage_change)
