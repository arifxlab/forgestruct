"""add reconstruction artifact ownership and project purge lifecycle

Revision ID: f4a2d8e617bc
Revises: c7f5a1d9e204
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4a2d8e617bc"
down_revision: str | Sequence[str] | None = "c7f5a1d9e204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _refuse_irreversible_downgrade() -> None:
    irreversible_state = bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM projects WHERE deletion_started_at IS NOT NULL "
                "UNION ALL SELECT 1 FROM processing_operations "
                "WHERE operation_type IN ('project_purge', 'reconstruction_generation', "
                "'reconstruction_validation', 'reconstruction_packaging') "
                "UNION ALL SELECT 1 FROM storage_write_intents WHERE project_id IS NOT NULL "
                "UNION ALL SELECT 1 FROM storage_write_intents "
                "WHERE reconstruction_job_id IS NOT NULL "
                "UNION ALL SELECT 1 FROM generated_project_validation_results "
                "UNION ALL SELECT 1 FROM reconstruction_repair_attempts "
                "UNION ALL SELECT 1 FROM output_packages "
                "UNION ALL SELECT 1 FROM generated_project_revisions)"
            )
        )
        .scalar_one()
    )
    if irreversible_state:
        raise RuntimeError("Cannot downgrade after parent-project purge state has been created.")


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("deletion_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("ck_projects_project_status"), "projects", type_="check")
    op.create_check_constraint(
        op.f("ck_projects_project_status"),
        "projects",
        "status IN ('active', 'archived', 'deleting', 'deleted')",
    )
    op.drop_constraint(op.f("ck_projects_archive_timestamp_consistent"), "projects", type_="check")
    op.create_check_constraint(
        op.f("ck_projects_archive_timestamp_consistent"),
        "projects",
        "(status = 'active' AND archived_at IS NULL) OR "
        "(status = 'archived' AND archived_at IS NOT NULL) OR "
        "status IN ('deleting', 'deleted')",
    )
    op.create_check_constraint(
        op.f("ck_projects_deletion_timestamps_consistent"),
        "projects",
        "(status IN ('active', 'archived') AND deletion_started_at IS NULL "
        "AND deleted_at IS NULL) OR "
        "(status = 'deleting' AND deletion_started_at IS NOT NULL AND deleted_at IS NULL) OR "
        "(status = 'deleted' AND deletion_started_at IS NOT NULL AND deleted_at IS NOT NULL)",
    )

    op.add_column("processing_operations", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.add_column(
        "processing_operations",
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_processing_operations_project_id_projects"),
        "processing_operations",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_processing_operations_reconstruction_job_id_reconstruction_jobs"),
        "processing_operations",
        "reconstruction_jobs",
        ["reconstruction_job_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.alter_column(
        "processing_operations", "file_asset_id", existing_type=sa.Uuid(), nullable=True
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=23),
        type_=sa.String(length=25),
        existing_nullable=False,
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
        "'reconstruction_packaging')",
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        "(operation_type = 'project_purge' AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NULL) OR "
        "(operation_type IN ('reconstruction_generation', 'reconstruction_validation', "
        "'reconstruction_packaging') "
        "AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL) OR "
        "(operation_type NOT IN ('project_purge', 'reconstruction_generation', "
        "'reconstruction_validation', 'reconstruction_packaging') "
        "AND file_asset_id IS NOT NULL AND project_id IS NULL AND reconstruction_job_id IS NULL)",
    )
    op.create_unique_constraint(
        op.f("uq_processing_operations_project_type_key"),
        "processing_operations",
        ["project_id", "operation_type", "operation_key"],
    )
    op.create_unique_constraint(
        op.f("uq_processing_operations_reconstruction_job_type_key"),
        "processing_operations",
        ["reconstruction_job_id", "operation_type", "operation_key"],
    )
    op.create_index(
        op.f("ix_processing_operations_project_id"), "processing_operations", ["project_id"]
    )
    op.create_index(
        op.f("ix_processing_operations_reconstruction_job_id"),
        "processing_operations",
        ["reconstruction_job_id"],
    )

    op.add_column("storage_write_intents", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_storage_write_intents_project_id_projects"),
        "storage_write_intents",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        op.f("ck_storage_write_intents_orphan_cleanup_unassociated"),
        "storage_write_intents",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_storage_write_intents_orphan_cleanup_unassociated"),
        "storage_write_intents",
        "is_orphan_cleanup = false OR (file_asset_id IS NULL AND registration_operation_id IS NULL "
        "AND transformation_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_storage_write_intents_project_object_kind_consistent"),
        "storage_write_intents",
        "project_id IS NULL OR (file_asset_id IS NULL AND registration_operation_id IS NULL "
        "AND transformation_id IS NULL AND object_kind = 'persistent_storage')",
    )
    op.create_index(
        op.f("ix_storage_write_intents_project_id"), "storage_write_intents", ["project_id"]
    )
    op.add_column(
        "storage_write_intents",
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_storage_write_intents_reconstruction_job_id_reconstruction_jobs"),
        "storage_write_intents",
        "reconstruction_jobs",
        ["reconstruction_job_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        op.f("ck_storage_write_intents_reconstruction_job_object_kind_consistent"),
        "storage_write_intents",
        "reconstruction_job_id IS NULL OR (project_id IS NOT NULL AND file_asset_id IS NULL "
        "AND registration_operation_id IS NULL AND transformation_id IS NULL "
        "AND object_kind = 'persistent_storage' AND is_orphan_cleanup = false)",
    )
    op.create_index(
        op.f("ix_storage_write_intents_reconstruction_job_id"),
        "storage_write_intents",
        ["reconstruction_job_id"],
    )
    op.create_unique_constraint(
        "plan_lineage_target_unique",
        "reconstruction_plans",
        ["reconstruction_job_id", "id", "revision", "content_sha256"],
    )

    op.create_table(
        "generated_project_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parent_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("generation_attempt_number", sa.Integer(), nullable=False),
        sa.Column("repair_attempt_number", sa.Integer(), nullable=True),
        sa.Column("supersedes_revision_id", sa.Uuid(), nullable=True),
        sa.Column("source_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("analysis_report_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_report_revision", sa.Integer(), nullable=False),
        sa.Column("analysis_report_sha256", sa.String(length=64), nullable=False),
        sa.Column("reconstruction_plan_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_plan_revision", sa.Integer(), nullable=False),
        sa.Column("reconstruction_plan_sha256", sa.String(length=64), nullable=False),
        sa.Column("generator_version", sa.String(length=100), nullable=False),
        sa.Column("toolchain_metadata", sa.JSON(), nullable=False),
        sa.Column("file_manifest", sa.JSON(), nullable=False),
        sa.Column("file_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("archive_sha256", sa.String(length=64), nullable=False),
        sa.Column("archive_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("manifest_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("archive_write_intent_id", sa.Uuid(), nullable=False),
        sa.Column("manifest_write_intent_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("limitation_codes", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "revision_number > 0",
            name=op.f("ck_generated_project_revisions_revision_number_positive"),
        ),
        sa.CheckConstraint(
            "generation_attempt_number > 0",
            name=op.f("ck_generated_project_revisions_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "repair_attempt_number IS NULL OR repair_attempt_number > 0",
            name=op.f("ck_generated_project_revisions_repair_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name=op.f("ck_generated_project_revisions_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(analysis_report_sha256) = 64",
            name=op.f("ck_generated_project_revisions_report_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(reconstruction_plan_sha256) = 64",
            name=op.f("ck_generated_project_revisions_plan_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(archive_sha256) = 64",
            name=op.f("ck_generated_project_revisions_archive_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(file_manifest_sha256) = 64",
            name=op.f("ck_generated_project_revisions_file_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "archive_size_bytes > 0",
            name=op.f("ck_generated_project_revisions_archive_size_positive"),
        ),
        sa.CheckConstraint(
            "manifest_size_bytes > 0",
            name=op.f("ck_generated_project_revisions_manifest_size_positive"),
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'partial')",
            name=op.f("ck_generated_project_revisions_outcome_eligible"),
        ),
        sa.CheckConstraint(
            "length(trim(generator_version)) > 0",
            name=op.f("ck_generated_project_revisions_generator_version_not_blank"),
        ),
        sa.CheckConstraint(
            "revision_number = 1 OR supersedes_revision_id IS NOT NULL",
            name=op.f("ck_generated_project_revisions_revision_supersedes_required"),
        ),
        sa.CheckConstraint(
            "archive_write_intent_id <> manifest_write_intent_id",
            name=op.f("ck_generated_project_revisions_storage_intents_distinct"),
        ),
        sa.UniqueConstraint("reconstruction_job_id", "revision_number", name="job_revision_unique"),
        sa.UniqueConstraint("reconstruction_job_id", "id", name="job_id_unique"),
        sa.UniqueConstraint(
            "archive_write_intent_id",
            name=op.f("uq_generated_project_revisions_archive_write_intent_id"),
        ),
        sa.UniqueConstraint(
            "manifest_write_intent_id",
            name=op.f("uq_generated_project_revisions_manifest_write_intent_id"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_project_id"],
            ["projects.id"],
            name=op.f("fk_generated_project_revisions_parent_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"],
            ["reconstruction_jobs.id"],
            name=op.f("fk_generated_project_revisions_reconstruction_job_id_reconstruction_jobs"),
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
            name=op.f("fk_generated_revision_exact_report"),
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
            name=op.f("fk_generated_revision_exact_plan"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "supersedes_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name=op.f("fk_generated_revision_supersedes_same_job"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["archive_write_intent_id"],
            ["storage_write_intents.id"],
            name=op.f(
                "fk_generated_project_revisions_archive_write_intent_id_storage_write_intents"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["manifest_write_intent_id"],
            ["storage_write_intents.id"],
            name=op.f(
                "fk_generated_project_revisions_manifest_write_intent_id_storage_write_intents"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generated_project_revisions")),
    )
    op.create_check_constraint(
        op.f("ck_generated_project_revisions_generated_project_outcome"),
        "generated_project_revisions",
        "outcome IN ('analysis_only', 'success', 'partial', 'failure', 'canceled')",
    )
    op.create_index(
        op.f("ix_generated_project_revisions_parent_project_id"),
        "generated_project_revisions",
        ["parent_project_id"],
    )
    op.create_table(
        "generated_project_validation_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("parent_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("generated_project_revision_id", sa.Uuid(), nullable=False),
        sa.Column("validation_attempt_number", sa.Integer(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("profile", sa.String(length=64), nullable=False),
        sa.Column("profile_version", sa.String(length=64), nullable=False),
        sa.Column("runtime_version", sa.String(length=128), nullable=False),
        sa.Column("source_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("archive_sha256", sa.String(length=64), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("cleanup_succeeded", sa.Boolean(), nullable=False),
        sa.Column("diagnostics", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "validation_attempt_number > 0",
            name=op.f("ck_generated_project_validation_results_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name=op.f("ck_generated_project_validation_results_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(archive_sha256) = 64",
            name=op.f("ck_generated_project_validation_results_archive_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(input_sha256) = 64",
            name=op.f("ck_generated_project_validation_results_input_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed', 'canceled')",
            name=op.f("ck_generated_project_validation_results_status_valid"),
        ),
        sa.CheckConstraint(
            "length(trim(profile_version)) > 0",
            name=op.f("ck_generated_project_validation_results_profile_version_not_blank"),
        ),
        sa.CheckConstraint(
            "length(trim(runtime_version)) > 0",
            name=op.f("ck_generated_project_validation_results_runtime_version_not_blank"),
        ),
        sa.CheckConstraint(
            "profile IN ('generated_project_security', 'generated_project_typecheck', "
            "'generated_project_build')",
            name=op.f("ck_generated_project_validation_results_profile_valid"),
        ),
        sa.UniqueConstraint(
            "generated_project_revision_id",
            "profile",
            "validation_attempt_number",
            name="revision_profile_attempt_unique",
        ),
        sa.UniqueConstraint("execution_id", name="execution_id_unique"),
        sa.ForeignKeyConstraint(
            ["parent_project_id"],
            ["projects.id"],
            name=op.f("fk_generated_project_validation_results_parent_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"],
            ["reconstruction_jobs.id"],
            name=op.f(
                "fk_generated_project_validation_results_reconstruction_job_id_reconstruction_jobs"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "generated_project_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name=op.f("fk_generated_validation_revision_same_job"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generated_project_validation_results")),
    )
    op.create_index(
        op.f("ix_generated_project_validation_results_parent_project_id"),
        "generated_project_validation_results",
        ["parent_project_id"],
    )
    op.create_table(
        "reconstruction_repair_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("parent_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("source_revision_id", sa.Uuid(), nullable=False),
        sa.Column("resulting_revision_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=100), nullable=False),
        sa.Column("triggering_findings", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "attempt_number > 0",
            name=op.f("ck_reconstruction_repair_attempts_attempt_number_positive"),
        ),
        sa.CheckConstraint(
            "status IN ('applied', 'skipped', 'failed')",
            name=op.f("ck_reconstruction_repair_attempts_status_valid"),
        ),
        sa.CheckConstraint(
            "length(trim(reason_code)) > 0",
            name=op.f("ck_reconstruction_repair_attempts_reason_code_not_blank"),
        ),
        sa.CheckConstraint(
            "status <> 'applied' OR resulting_revision_id IS NOT NULL",
            name=op.f("ck_reconstruction_repair_attempts_applied_revision_required"),
        ),
        sa.CheckConstraint(
            "status IN ('applied', 'skipped', 'failed')",
            name=op.f("ck_reconstruction_repair_attempts_reconstruction_repair_status"),
        ),
        sa.UniqueConstraint("reconstruction_job_id", "attempt_number", name="job_attempt_unique"),
        sa.ForeignKeyConstraint(
            ["parent_project_id"],
            ["projects.id"],
            name=op.f("fk_reconstruction_repair_attempts_parent_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"],
            ["reconstruction_jobs.id"],
            name=op.f(
                "fk_reconstruction_repair_attempts_reconstruction_job_id_reconstruction_jobs"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "source_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name=op.f("fk_repair_source_revision_same_job"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "resulting_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name=op.f("fk_repair_result_revision_same_job"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconstruction_repair_attempts")),
    )
    op.create_index(
        op.f("ix_reconstruction_repair_attempts_parent_project_id"),
        "reconstruction_repair_attempts",
        ["parent_project_id"],
    )
    op.create_table(
        "output_packages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("parent_project_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_job_id", sa.Uuid(), nullable=False),
        sa.Column("generated_project_revision_id", sa.Uuid(), nullable=False),
        sa.Column("source_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("analysis_report_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_report_revision", sa.Integer(), nullable=False),
        sa.Column("analysis_report_sha256", sa.String(length=64), nullable=False),
        sa.Column("reconstruction_plan_id", sa.Uuid(), nullable=False),
        sa.Column("reconstruction_plan_revision", sa.Integer(), nullable=False),
        sa.Column("reconstruction_plan_sha256", sa.String(length=64), nullable=False),
        sa.Column("package_version", sa.String(length=64), nullable=False),
        sa.Column("toolchain_metadata", sa.JSON(), nullable=False),
        sa.Column("package_manifest", sa.JSON(), nullable=False),
        sa.Column("package_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("package_manifest_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("package_sha256", sa.String(length=64), nullable=False),
        sa.Column("package_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("package_write_intent_id", sa.Uuid(), nullable=False),
        sa.Column("validation_result_ids", sa.JSON(), nullable=False),
        sa.Column("mandatory_profile_versions", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("limitation_codes", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "length(source_manifest_sha256) = 64",
            name=op.f("ck_output_packages_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(analysis_report_sha256) = 64",
            name=op.f("ck_output_packages_report_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(reconstruction_plan_sha256) = 64",
            name=op.f("ck_output_packages_plan_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(package_manifest_sha256) = 64",
            name=op.f("ck_output_packages_package_manifest_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "length(package_sha256) = 64",
            name=op.f("ck_output_packages_package_sha256_length_valid"),
        ),
        sa.CheckConstraint(
            "package_size_bytes > 0", name=op.f("ck_output_packages_package_size_positive")
        ),
        sa.CheckConstraint(
            "package_manifest_size_bytes > 0",
            name=op.f("ck_output_packages_package_manifest_size_positive"),
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'partial')", name=op.f("ck_output_packages_outcome_eligible")
        ),
        sa.CheckConstraint(
            "length(trim(package_version)) > 0",
            name=op.f("ck_output_packages_package_version_not_blank"),
        ),
        sa.CheckConstraint(
            "outcome IN ('analysis_only', 'success', 'partial', 'failure', 'canceled')",
            name=op.f("ck_output_packages_output_package_outcome"),
        ),
        sa.UniqueConstraint("generated_project_revision_id", name="revision_package_unique"),
        sa.UniqueConstraint("package_write_intent_id", name="package_write_intent_unique"),
        sa.ForeignKeyConstraint(
            ["parent_project_id"],
            ["projects.id"],
            name=op.f("fk_output_packages_parent_project_id_projects"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id"],
            ["reconstruction_jobs.id"],
            name=op.f("fk_output_packages_reconstruction_job_id_reconstruction_jobs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reconstruction_job_id", "generated_project_revision_id"],
            ["generated_project_revisions.reconstruction_job_id", "generated_project_revisions.id"],
            name=op.f("fk_output_package_revision_same_job"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["package_write_intent_id"],
            ["storage_write_intents.id"],
            name=op.f("fk_output_packages_package_write_intent_id_storage_write_intents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_output_packages")),
    )
    op.create_index(
        op.f("ix_output_packages_parent_project_id"),
        "output_packages",
        ["parent_project_id"],
    )
    op.execute(
        "CREATE FUNCTION prevent_generated_project_revision_mutation() RETURNS trigger AS $$ "
        "BEGIN IF TG_OP = 'DELETE' THEN "
        "IF NOT EXISTS (SELECT 1 FROM projects WHERE id = OLD.parent_project_id "
        "AND status = 'deleting') THEN "
        "RAISE EXCEPTION 'published generated-project revisions are immutable'; "
        "END IF; RETURN OLD; END IF; "
        "RAISE EXCEPTION 'published generated-project revisions are immutable'; "
        "END; $$ LANGUAGE plpgsql"
    )
    op.execute(
        "CREATE TRIGGER trg_generated_project_revisions_immutable "
        "BEFORE UPDATE OR DELETE ON generated_project_revisions "
        "FOR EACH ROW EXECUTE FUNCTION prevent_generated_project_revision_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_generated_project_validation_results_immutable "
        "BEFORE UPDATE OR DELETE ON generated_project_validation_results "
        "FOR EACH ROW EXECUTE FUNCTION prevent_generated_project_revision_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_reconstruction_repair_attempts_immutable "
        "BEFORE UPDATE OR DELETE ON reconstruction_repair_attempts "
        "FOR EACH ROW EXECUTE FUNCTION prevent_generated_project_revision_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_output_packages_immutable "
        "BEFORE UPDATE OR DELETE ON output_packages "
        "FOR EACH ROW EXECUTE FUNCTION prevent_generated_project_revision_mutation()"
    )


def downgrade() -> None:
    _refuse_irreversible_downgrade()

    op.execute("DROP TRIGGER trg_output_packages_immutable ON output_packages")

    op.execute(
        "DROP TRIGGER trg_reconstruction_repair_attempts_immutable "
        "ON reconstruction_repair_attempts"
    )
    op.execute(
        "DROP TRIGGER trg_generated_project_validation_results_immutable "
        "ON generated_project_validation_results"
    )
    op.execute(
        "DROP TRIGGER trg_generated_project_revisions_immutable ON generated_project_revisions"
    )
    op.execute("DROP FUNCTION prevent_generated_project_revision_mutation()")
    op.drop_index(op.f("ix_output_packages_parent_project_id"), table_name="output_packages")
    op.drop_table("output_packages")
    op.drop_index(
        op.f("ix_reconstruction_repair_attempts_parent_project_id"),
        table_name="reconstruction_repair_attempts",
    )
    op.drop_table("reconstruction_repair_attempts")
    op.drop_index(
        op.f("ix_generated_project_validation_results_parent_project_id"),
        table_name="generated_project_validation_results",
    )
    op.drop_table("generated_project_validation_results")
    op.drop_index(
        op.f("ix_generated_project_revisions_parent_project_id"),
        table_name="generated_project_revisions",
    )
    op.drop_table("generated_project_revisions")
    op.drop_constraint(
        "plan_lineage_target_unique",
        "reconstruction_plans",
        type_="unique",
    )

    op.drop_index(op.f("ix_storage_write_intents_project_id"), table_name="storage_write_intents")
    op.drop_constraint(
        op.f("ck_storage_write_intents_project_object_kind_consistent"),
        "storage_write_intents",
        type_="check",
    )
    op.drop_index(
        op.f("ix_storage_write_intents_reconstruction_job_id"),
        table_name="storage_write_intents",
    )
    op.drop_constraint(
        op.f("ck_storage_write_intents_reconstruction_job_object_kind_consistent"),
        "storage_write_intents",
        type_="check",
    )
    op.drop_constraint(
        op.f("fk_storage_write_intents_reconstruction_job_id_reconstruction_jobs"),
        "storage_write_intents",
        type_="foreignkey",
    )
    op.drop_column("storage_write_intents", "reconstruction_job_id")
    op.drop_constraint(
        op.f("ck_storage_write_intents_orphan_cleanup_unassociated"),
        "storage_write_intents",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_storage_write_intents_orphan_cleanup_unassociated"),
        "storage_write_intents",
        "is_orphan_cleanup = false OR (file_asset_id IS NULL AND registration_operation_id IS NULL "
        "AND transformation_id IS NULL)",
    )
    op.drop_constraint(
        op.f("fk_storage_write_intents_project_id_projects"),
        "storage_write_intents",
        type_="foreignkey",
    )
    op.drop_column("storage_write_intents", "project_id")

    op.drop_index(op.f("ix_processing_operations_project_id"), table_name="processing_operations")
    op.drop_constraint(
        op.f("uq_processing_operations_project_type_key"),
        "processing_operations",
        type_="unique",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_owner_consistent"),
        "processing_operations",
        type_="check",
    )
    op.drop_index(
        op.f("ix_processing_operations_reconstruction_job_id"),
        table_name="processing_operations",
    )
    op.drop_constraint(
        op.f("uq_processing_operations_reconstruction_job_type_key"),
        "processing_operations",
        type_="unique",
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
        "'project_inventory', 'ai_analysis', 'file_purge')",
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=25),
        type_=sa.String(length=23),
        existing_nullable=False,
    )
    op.alter_column(
        "processing_operations", "file_asset_id", existing_type=sa.Uuid(), nullable=False
    )
    op.drop_constraint(
        op.f("fk_processing_operations_project_id_projects"),
        "processing_operations",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_processing_operations_reconstruction_job_id_reconstruction_jobs"),
        "processing_operations",
        type_="foreignkey",
    )
    op.drop_column("processing_operations", "reconstruction_job_id")
    op.drop_column("processing_operations", "project_id")

    op.drop_constraint(
        op.f("ck_projects_deletion_timestamps_consistent"), "projects", type_="check"
    )
    op.drop_constraint(op.f("ck_projects_archive_timestamp_consistent"), "projects", type_="check")
    op.create_check_constraint(
        op.f("ck_projects_archive_timestamp_consistent"),
        "projects",
        "(status = 'active' AND archived_at IS NULL) OR "
        "(status = 'archived' AND archived_at IS NOT NULL)",
    )
    op.drop_constraint(op.f("ck_projects_project_status"), "projects", type_="check")
    op.create_check_constraint(
        op.f("ck_projects_project_status"),
        "projects",
        "status IN ('active', 'archived')",
    )
    op.drop_column("projects", "deleted_at")
    op.drop_column("projects", "deletion_started_at")
