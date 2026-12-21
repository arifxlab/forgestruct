"""Add project-scoped modernization runs and immutable analysis plans."""

import sqlalchemy as sa
from alembic import op

revision = "d7b1c9a4f263"
down_revision = "f4a2d8e617bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "id_project_lineage_unique", "reconstruction_projects", ["id", "project_id"]
    )
    op.create_unique_constraint(
        "id_session_lineage_unique", "reconstruction_jobs", ["id", "reconstruction_project_id"]
    )
    op.create_unique_constraint(
        "id_manifest_lineage_unique", "reconstruction_jobs", ["id", "manifest_sha256"]
    )
    op.create_unique_constraint(
        "revision_artifact_lineage_unique",
        "generated_project_revisions",
        ["reconstruction_job_id", "id", "archive_sha256", "file_manifest_sha256"],
    )

    op.create_table(
        "modernization_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("parent_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("input_revision_id", sa.Uuid(), nullable=False),
        sa.Column("input_archive_sha256", sa.String(length=64), nullable=False),
        sa.Column("input_file_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("analysis_report_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_report_revision", sa.Integer(), nullable=False),
        sa.Column("analysis_report_sha256", sa.String(length=64), nullable=False),
        sa.Column("reconstruction_plan_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_plan_revision", sa.Integer(), nullable=False),
        sa.Column("reconstruction_plan_sha256", sa.String(length=64), nullable=False),
        sa.Column("input_outcome", sa.String(length=32), nullable=False),
        sa.Column("partial_baseline_acknowledged", sa.Boolean(), nullable=False),
        sa.Column("acknowledged_limitation_codes", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name=op.f("ck_modernization_runs_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(input_archive_sha256) = 64",
            name=op.f("ck_modernization_runs_archive_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(input_file_manifest_sha256) = 64",
            name=op.f("ck_modernization_runs_file_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(analysis_report_sha256) = 64",
            name=op.f("ck_modernization_runs_report_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(reconstruction_plan_sha256) = 64",
            name=op.f("ck_modernization_runs_plan_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f("ck_modernization_runs_attempt_count_non_negative"),
        ),
        sa.CheckConstraint(
            "input_outcome IN ('success', 'partial')",
            name=op.f("ck_modernization_runs_input_outcome_valid"),
        ),
        sa.CheckConstraint(
            "((status IN ('queued', 'running') AND outcome IS NULL) OR "
            "(status = 'succeeded' AND outcome = 'analysis_only') OR "
            "(status = 'failed' AND outcome = 'failure') OR "
            "(status = 'canceled' AND outcome = 'canceled'))",
            name=op.f("ck_modernization_runs_status_outcome_consistent"),
        ),
        sa.CheckConstraint(
            "input_outcome <> 'partial' OR partial_baseline_acknowledged = true",
            name=op.f("ck_modernization_runs_partial_baseline_acknowledged"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'canceled')",
            name=op.f("ck_modernization_runs_modernization_run_status"),
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('analysis_only', 'success', 'partial', 'failure', 'canceled')",
            name=op.f("ck_modernization_runs_modernization_outcome"),
        ),
        sa.ForeignKeyConstraint(["parent_project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["reconstruction_project_id", "parent_project_id"],
            ["reconstruction_projects.id", "reconstruction_projects.project_id"],
            name="fk_modernization_run_session_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "reconstruction_project_id"],
            ["reconstruction_jobs.id", "reconstruction_jobs.reconstruction_project_id"],
            name="fk_modernization_run_job_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "source_manifest_sha256"],
            ["reconstruction_jobs.id", "reconstruction_jobs.manifest_sha256"],
            name="fk_modernization_run_source_manifest",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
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
        sa.PrimaryKeyConstraint("id", name="pk_modernization_runs"),
        sa.UniqueConstraint(
            "id", "parent_project_id", "reconstruction_job_id", name="run_owner_lineage_unique"
        ),
    )
    op.create_index(
        "ix_modernization_runs_project_created",
        "modernization_runs",
        ["parent_project_id", "created_at"],
    )
    op.create_index(
        "ix_modernization_runs_job_created",
        "modernization_runs",
        ["reconstruction_job_id", "created_at"],
    )

    op.create_table(
        "modernization_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("modernization_run_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("payload_schema_version", sa.Integer(), nullable=False),
        sa.Column("canonicalization_version", sa.Integer(), nullable=False),
        sa.Column("analyzer_version", sa.String(length=100), nullable=False),
        sa.CheckConstraint("revision > 0", name=op.f("ck_modernization_plans_revision_positive")),
        sa.CheckConstraint(
            "length(content_sha256) = 64",
            name=op.f("ck_modernization_plans_content_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "payload_schema_version > 0",
            name=op.f("ck_modernization_plans_payload_schema_version_positive"),
        ),
        sa.CheckConstraint(
            "canonicalization_version > 0",
            name=op.f("ck_modernization_plans_canonicalization_version_positive"),
        ),
        sa.CheckConstraint(
            "length(trim(analyzer_version)) > 0",
            name=op.f("ck_modernization_plans_analyzer_version_not_blank"),
        ),
        sa.ForeignKeyConstraint(
            ["modernization_run_id"],
            ["modernization_runs.id"],
            name="fk_modernization_plan_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_modernization_plans"),
        sa.UniqueConstraint("modernization_run_id", "revision", name="run_revision_unique"),
        sa.UniqueConstraint("modernization_run_id", "id", name="run_id_unique"),
        sa.UniqueConstraint(
            "modernization_run_id",
            "id",
            "revision",
            "content_sha256",
            name="modernization_plan_lineage_target_unique",
        ),
    )
    op.create_index(
        "ix_modernization_plans_run_created",
        "modernization_plans",
        ["modernization_run_id", "created_at"],
    )

    op.add_column(
        "processing_operations", sa.Column("modernization_run_id", sa.Uuid(), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_processing_operations_modernization_run_id_modernization_runs"),
        "processing_operations",
        "modernization_runs",
        ["modernization_run_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_processing_operations_modernization_owner",
        "processing_operations",
        "modernization_runs",
        ["modernization_run_id", "project_id", "reconstruction_job_id"],
        ["id", "parent_project_id", "reconstruction_job_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_processing_operations_modernization_run_id"),
        "processing_operations",
        ["modernization_run_id"],
    )
    op.create_unique_constraint(
        "uq_processing_operations_modernization_run_type_key",
        "processing_operations",
        ["modernization_run_id", "operation_type", "operation_key"],
    )
    op.create_unique_constraint(
        "uq_processing_operations_modernization_run",
        "processing_operations",
        ["modernization_run_id"],
    )
    op.drop_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        "(operation_type = 'project_purge' AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NULL "
        "AND modernization_run_id IS NULL) OR "
        "(operation_type IN ('reconstruction_generation', 'reconstruction_validation', "
        "'reconstruction_packaging') AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL "
        "AND modernization_run_id IS NULL) OR "
        "(operation_type = 'modernization_analysis' AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL "
        "AND modernization_run_id IS NOT NULL) OR "
        "(operation_type NOT IN ('project_purge', 'reconstruction_generation', "
        "'reconstruction_validation', 'reconstruction_packaging', 'modernization_analysis') "
        "AND file_asset_id IS NOT NULL AND project_id IS NULL "
        "AND reconstruction_job_id IS NULL AND modernization_run_id IS NULL)",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'txt_extraction', "
        "'project_inventory', 'ai_analysis', 'file_purge', 'project_purge', "
        "'reconstruction_generation', 'reconstruction_validation', "
        "'reconstruction_packaging', 'modernization_analysis')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM modernization_runs LIMIT 1")).first() is not None:
        raise RuntimeError("Cannot downgrade M12.7 modernization records after runs are created.")

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'txt_extraction', "
        "'project_inventory', 'ai_analysis', 'file_purge', 'project_purge', "
        "'reconstruction_generation', 'reconstruction_validation', 'reconstruction_packaging')",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        "(operation_type = 'project_purge' AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NULL) OR "
        "(operation_type IN ('reconstruction_generation', 'reconstruction_validation', "
        "'reconstruction_packaging') AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL) OR "
        "(operation_type NOT IN ('project_purge', 'reconstruction_generation', "
        "'reconstruction_validation', 'reconstruction_packaging') "
        "AND file_asset_id IS NOT NULL AND project_id IS NULL AND reconstruction_job_id IS NULL)",
    )
    op.drop_constraint(
        "uq_processing_operations_modernization_run",
        "processing_operations",
        type_="unique",
    )
    op.drop_constraint(
        "uq_processing_operations_modernization_run_type_key",
        "processing_operations",
        type_="unique",
    )
    op.drop_index(
        op.f("ix_processing_operations_modernization_run_id"),
        table_name="processing_operations",
    )
    op.drop_constraint(
        "fk_processing_operations_modernization_owner",
        "processing_operations",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_processing_operations_modernization_run_id_modernization_runs"),
        "processing_operations",
        type_="foreignkey",
    )
    op.drop_column("processing_operations", "modernization_run_id")
    op.drop_index("ix_modernization_plans_run_created", table_name="modernization_plans")
    op.drop_table("modernization_plans")
    op.drop_index("ix_modernization_runs_job_created", table_name="modernization_runs")
    op.drop_index("ix_modernization_runs_project_created", table_name="modernization_runs")
    op.drop_table("modernization_runs")
    op.drop_constraint(
        "revision_artifact_lineage_unique", "generated_project_revisions", type_="unique"
    )
    op.drop_constraint("id_manifest_lineage_unique", "reconstruction_jobs", type_="unique")
    op.drop_constraint("id_session_lineage_unique", "reconstruction_jobs", type_="unique")
    op.drop_constraint("id_project_lineage_unique", "reconstruction_projects", type_="unique")
