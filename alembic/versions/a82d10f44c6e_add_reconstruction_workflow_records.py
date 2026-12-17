"""add reconstruction workflow records

Revision ID: a82d10f44c6e
Revises: a9f11c72e6d4
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a82d10f44c6e"
down_revision: str | Sequence[str] | None = "a9f11c72e6d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(*values: str, name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "reconstruction_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(150), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "length(trim(display_name)) > 0",
            name="ck_reconstruction_projects_display_name_not_blank",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconstruction_projects_project_created",
        "reconstruction_projects",
        ["project_id", "created_at"],
    )

    op.create_table(
        "reconstruction_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "strategy",
            _enum("faithful", "modernization", name="reconstruction_strategy"),
            nullable=False,
        ),
        sa.Column(
            "reconstruction_mode",
            _enum("analysis_only", "reconstruction", name="reconstruction_mode"),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                "canceled",
                name="reconstruction_job_status",
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column(
            "outcome",
            _enum(
                "analysis_only",
                "success",
                "partial",
                "failure",
                "canceled",
                name="reconstruction_outcome",
            ),
            nullable=True,
        ),
        sa.Column("analysis_report_id", sa.Uuid(), nullable=True),
        sa.Column("reconstruction_plan_id", sa.Uuid(), nullable=True),
        sa.Column(
            "current_stage",
            _enum(
                "intake",
                "classification",
                "asset_dependency_analysis",
                "behavior_ui_analysis",
                "planning",
                "generation",
                "validation",
                "repair",
                "packaging",
                name="reconstruction_stage",
            ),
            nullable=True,
        ),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("recovery_count", sa.Integer(), server_default="0", nullable=False),
        *_timestamps(),
        sa.CheckConstraint("source_count > 0", name="ck_reconstruction_jobs_source_count_positive"),
        sa.CheckConstraint(
            "length(manifest_sha256) = 64",
            name="ck_reconstruction_jobs_manifest_sha256_length_valid",
        ),
        sa.CheckConstraint(
            "recovery_count >= 0", name="ck_reconstruction_jobs_recovery_count_non_negative"
        ),
        sa.CheckConstraint(
            "((status IN ('queued', 'running') AND outcome IS NULL) OR "
            "(status = 'succeeded' AND outcome IS NOT NULL "
            "AND outcome IN ('analysis_only', 'success', 'partial')) OR "
            "(status = 'failed' AND outcome IS NOT NULL AND outcome = 'failure') OR "
            "(status = 'canceled' AND outcome IS NOT NULL AND outcome = 'canceled'))",
            name="ck_reconstruction_jobs_status_outcome_consistent",
        ),
        sa.CheckConstraint(
            "(outcome <> 'analysis_only' OR reconstruction_mode = 'analysis_only') AND "
            "(reconstruction_mode <> 'analysis_only' OR outcome IS NULL "
            "OR outcome = 'analysis_only')",
            name="ck_reconstruction_jobs_outcome_mode_valid",
        ),
        sa.CheckConstraint(
            "outcome <> 'analysis_only' OR "
            "(analysis_report_id IS NOT NULL AND reconstruction_plan_id IS NOT NULL)",
            name="ck_reconstruction_jobs_outcome_artifacts_required",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_project_id"], ["reconstruction_projects.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconstruction_jobs_session_created",
        "reconstruction_jobs",
        ["reconstruction_project_id", "created_at"],
    )
    op.create_index(
        "ix_reconstruction_jobs_status_created", "reconstruction_jobs", ["status", "created_at"]
    )

    op.create_table(
        "reconstruction_job_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("source_path", sa.String(1024), nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_size_bytes", sa.BigInteger(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "length(trim(role)) > 0", name="ck_reconstruction_job_sources_role_not_blank"
        ),
        sa.CheckConstraint(
            "length(trim(source_path)) > 0",
            name="ck_reconstruction_job_sources_source_path_not_blank",
        ),
        sa.CheckConstraint(
            "length(source_sha256) = 64",
            name="ck_reconstruction_job_sources_source_sha256_length_valid",
        ),
        sa.CheckConstraint(
            "source_size_bytes >= 0",
            name="ck_reconstruction_job_sources_source_size_bytes_non_negative",
        ),
        sa.ForeignKeyConstraint(["file_asset_id"], ["file_assets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reconstruction_job_id", "file_asset_id", name="job_asset_unique"),
        sa.UniqueConstraint("reconstruction_job_id", "source_path", name="job_path_unique"),
    )
    op.create_index(
        "ix_reconstruction_job_sources_file_asset", "reconstruction_job_sources", ["file_asset_id"]
    )

    op.create_table(
        "reconstruction_stage_checkpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column(
            "stage",
            _enum(
                "intake",
                "classification",
                "asset_dependency_analysis",
                "behavior_ui_analysis",
                "planning",
                "generation",
                "validation",
                "repair",
                "packaging",
                name="reconstruction_checkpoint_stage",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum(
                "pending",
                "running",
                "succeeded",
                "failed",
                "skipped",
                name="reconstruction_checkpoint_status",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("recovery_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("checkpoint_data", sa.JSON(), nullable=True),
        sa.Column("last_error_code", sa.String(100), nullable=True),
        sa.Column("last_error", sa.String(2000), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_reconstruction_stage_checkpoints_attempt_count_non_negative",
        ),
        sa.CheckConstraint(
            "max_attempts > 0", name="ck_reconstruction_stage_checkpoints_max_attempts_positive"
        ),
        sa.CheckConstraint(
            "recovery_count >= 0",
            name="ck_reconstruction_stage_checkpoints_recovery_count_non_negative",
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND started_at IS NULL AND finished_at IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL AND finished_at IS NULL) OR "
            "(status IN ('succeeded', 'failed', 'skipped') AND finished_at IS NOT NULL)",
            name="ck_reconstruction_stage_checkpoints_time_state_valid",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reconstruction_job_id", "stage", name="job_stage_unique"),
    )
    op.create_index(
        "ix_reconstruction_stage_checkpoints_status", "reconstruction_stage_checkpoints", ["status"]
    )

    op.create_table(
        "reconstruction_stage_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column(
            "stage",
            _enum(
                "intake",
                "classification",
                "asset_dependency_analysis",
                "behavior_ui_analysis",
                "planning",
                "generation",
                "validation",
                "repair",
                "packaging",
                name="reconstruction_attempt_stage",
            ),
            nullable=False,
        ),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(100), nullable=False),
        sa.Column("error", sa.String(2000), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "attempt_number > 0", name="ck_reconstruction_stage_attempts_attempt_number_positive"
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "stage"],
            [
                "reconstruction_stage_checkpoints.reconstruction_job_id",
                "reconstruction_stage_checkpoints.stage",
            ],
            name="fk_reconstruction_stage_attempts_checkpoint",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reconstruction_job_id", "stage", "attempt_number", name="job_stage_attempt_unique"
        ),
    )

    op.create_table(
        "analysis_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("source_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("revision > 0", name="ck_analysis_reports_revision_positive"),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name="ck_analysis_reports_manifest_sha256_length_valid",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reconstruction_job_id", "revision", name="report_job_revision_unique"),
        sa.UniqueConstraint("reconstruction_job_id", "id", name="report_job_id_unique"),
    )

    op.create_table(
        "reconstruction_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_report_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("source_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("revision > 0", name="ck_reconstruction_plans_revision_positive"),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name="ck_reconstruction_plans_manifest_sha256_length_valid",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "analysis_report_id"],
            ["analysis_reports.reconstruction_job_id", "analysis_reports.id"],
            ondelete="RESTRICT",
            name="fk_reconstruction_plans_job_analysis_report",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"], ["reconstruction_jobs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reconstruction_job_id", "revision", name="plan_job_revision_unique"),
        sa.UniqueConstraint("reconstruction_job_id", "id", name="plan_job_id_unique"),
    )

    op.create_foreign_key(
        "fk_reconstruction_jobs_analysis_report_same_job",
        "reconstruction_jobs",
        "analysis_reports",
        ["id", "analysis_report_id"],
        ["reconstruction_job_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_reconstruction_jobs_plan_same_job",
        "reconstruction_jobs",
        "reconstruction_plans",
        ["id", "reconstruction_plan_id"],
        ["reconstruction_job_id", "id"],
        ondelete="RESTRICT",
    )

    op.execute(
        "CREATE FUNCTION prevent_reconstruction_evidence_mutation() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN "
        "RAISE EXCEPTION 'reconstruction evidence is immutable'; END; $$"
    )
    for table in (
        "reconstruction_job_sources",
        "analysis_reports",
        "reconstruction_plans",
        "reconstruction_stage_attempts",
    ):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION prevent_reconstruction_evidence_mutation()"
        )
    op.execute(
        "CREATE FUNCTION prevent_reconstruction_job_manifest_mutation() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN IF OLD.manifest_sha256 IS DISTINCT FROM NEW.manifest_sha256 "
        "OR OLD.source_count IS DISTINCT FROM NEW.source_count THEN "
        "RAISE EXCEPTION 'reconstruction job source manifest is immutable'; "
        "END IF; RETURN NEW; END; $$"
    )
    op.execute(
        "CREATE TRIGGER reconstruction_jobs_manifest_immutable "
        "BEFORE UPDATE OF manifest_sha256, source_count ON reconstruction_jobs "
        "FOR EACH ROW EXECUTE FUNCTION prevent_reconstruction_job_manifest_mutation()"
    )
    op.execute(
        "CREATE FUNCTION prevent_running_checkpoint_terminal_job() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN "
        "IF NEW.status IN ('succeeded', 'failed', 'canceled') AND EXISTS "
        "(SELECT 1 FROM reconstruction_stage_checkpoints WHERE reconstruction_job_id = NEW.id "
        "AND status = 'running') THEN "
        "RAISE EXCEPTION 'terminal reconstruction job has running checkpoint'; "
        "END IF; RETURN NEW; END; $$"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER reconstruction_job_terminal_checkpoint_guard "
        "AFTER UPDATE ON reconstruction_jobs DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION prevent_running_checkpoint_terminal_job()"
    )
    op.execute(
        "CREATE FUNCTION prevent_running_checkpoint_on_terminal_job() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN IF NEW.status = 'running' AND EXISTS "
        "(SELECT 1 FROM reconstruction_jobs WHERE id = NEW.reconstruction_job_id "
        "AND status IN ('succeeded', 'failed', 'canceled')) THEN "
        "RAISE EXCEPTION 'terminal reconstruction job cannot have running checkpoint'; "
        "END IF; RETURN NEW; END; $$"
    )
    op.execute(
        "CREATE TRIGGER reconstruction_checkpoint_terminal_guard "
        "BEFORE INSERT OR UPDATE OF status ON reconstruction_stage_checkpoints "
        "FOR EACH ROW EXECUTE FUNCTION prevent_running_checkpoint_on_terminal_job()"
    )
    op.execute(
        "CREATE FUNCTION prevent_additional_reconstruction_source() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ DECLARE expected_count INTEGER; actual_count INTEGER; BEGIN "
        "SELECT source_count INTO expected_count FROM reconstruction_jobs "
        "WHERE id = NEW.reconstruction_job_id FOR UPDATE; "
        "SELECT count(*) INTO actual_count FROM reconstruction_job_sources "
        "WHERE reconstruction_job_id = NEW.reconstruction_job_id; "
        "IF expected_count IS NULL OR actual_count >= expected_count THEN "
        "RAISE EXCEPTION 'reconstruction source manifest is sealed'; END IF; RETURN NEW; END; $$"
    )
    op.execute(
        "CREATE TRIGGER reconstruction_job_sources_insert_guard "
        "BEFORE INSERT ON reconstruction_job_sources "
        "FOR EACH ROW EXECUTE FUNCTION prevent_additional_reconstruction_source()"
    )
    op.execute(
        "CREATE FUNCTION validate_reconstruction_source_count() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ DECLARE actual_count INTEGER; BEGIN "
        "SELECT count(*) INTO actual_count FROM reconstruction_job_sources "
        "WHERE reconstruction_job_id = NEW.id; "
        "IF actual_count <> NEW.source_count THEN "
        "RAISE EXCEPTION 'reconstruction source manifest entry count does not match'; "
        "END IF; RETURN NEW; END; $$"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER reconstruction_jobs_source_count_complete "
        "AFTER INSERT ON reconstruction_jobs DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION validate_reconstruction_source_count()"
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS reconstruction_jobs_source_count_complete ON reconstruction_jobs"
    )
    op.execute("DROP FUNCTION IF EXISTS validate_reconstruction_source_count()")
    op.execute(
        "DROP TRIGGER IF EXISTS reconstruction_job_sources_insert_guard "
        "ON reconstruction_job_sources"
    )
    op.execute("DROP FUNCTION IF EXISTS prevent_additional_reconstruction_source()")
    op.execute(
        "DROP TRIGGER IF EXISTS reconstruction_checkpoint_terminal_guard "
        "ON reconstruction_stage_checkpoints"
    )
    op.execute("DROP FUNCTION IF EXISTS prevent_running_checkpoint_on_terminal_job()")
    op.execute(
        "DROP TRIGGER IF EXISTS reconstruction_job_terminal_checkpoint_guard ON reconstruction_jobs"
    )
    op.execute("DROP FUNCTION IF EXISTS prevent_running_checkpoint_terminal_job()")
    op.execute(
        "DROP TRIGGER IF EXISTS reconstruction_jobs_manifest_immutable ON reconstruction_jobs"
    )
    op.execute("DROP FUNCTION IF EXISTS prevent_reconstruction_job_manifest_mutation()")
    op.drop_constraint(
        "fk_reconstruction_jobs_plan_same_job", "reconstruction_jobs", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_reconstruction_jobs_analysis_report_same_job", "reconstruction_jobs", type_="foreignkey"
    )
    for table in (
        "reconstruction_job_sources",
        "analysis_reports",
        "reconstruction_plans",
        "reconstruction_stage_attempts",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table}")
    op.execute("DROP FUNCTION IF EXISTS prevent_reconstruction_evidence_mutation()")
    op.drop_table("reconstruction_plans")
    op.drop_table("analysis_reports")
    op.drop_table("reconstruction_stage_attempts")
    op.drop_index(
        "ix_reconstruction_stage_checkpoints_status", table_name="reconstruction_stage_checkpoints"
    )
    op.drop_table("reconstruction_stage_checkpoints")
    op.drop_index(
        "ix_reconstruction_job_sources_file_asset", table_name="reconstruction_job_sources"
    )
    op.drop_table("reconstruction_job_sources")
    op.drop_index("ix_reconstruction_jobs_status_created", table_name="reconstruction_jobs")
    op.drop_index("ix_reconstruction_jobs_session_created", table_name="reconstruction_jobs")
    op.drop_table("reconstruction_jobs")
    op.drop_index(
        "ix_reconstruction_projects_project_created", table_name="reconstruction_projects"
    )
    op.drop_table("reconstruction_projects")
