"""add durable reconstruction analysis operation"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9c2a3715f04"
down_revision: str | Sequence[str] | None = "d7b1c9a4f263"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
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
        "'reconstruction_analysis', 'reconstruction_generation', "
        "'reconstruction_validation', 'reconstruction_packaging', 'modernization_analysis')",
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
        "(operation_type IN ('reconstruction_analysis', 'reconstruction_generation', "
        "'reconstruction_validation', 'reconstruction_packaging') "
        "AND file_asset_id IS NULL AND project_id IS NOT NULL "
        "AND reconstruction_job_id IS NOT NULL AND modernization_run_id IS NULL) OR "
        "(operation_type = 'modernization_analysis' AND file_asset_id IS NULL "
        "AND project_id IS NOT NULL AND reconstruction_job_id IS NOT NULL "
        "AND modernization_run_id IS NOT NULL) OR "
        "(operation_type NOT IN ('project_purge', 'reconstruction_analysis', "
        "'reconstruction_generation', 'reconstruction_validation', "
        "'reconstruction_packaging', 'modernization_analysis') "
        "AND file_asset_id IS NOT NULL AND project_id IS NULL "
        "AND reconstruction_job_id IS NULL AND modernization_run_id IS NULL)",
    )
    op.get_bind().execute(
        sa.text(
            "INSERT INTO processing_operations ("
            "id, file_asset_id, project_id, reconstruction_job_id, modernization_run_id, "
            "operation_type, operation_key, status, attempt_count, lease_generation"
            ") "
            "SELECT gen_random_uuid(), NULL, reconstruction_projects.project_id, "
            "reconstruction_jobs.id, NULL, 'reconstruction_analysis', "
            "'reconstruction-analysis-v1:' || reconstruction_jobs.id::text, 'pending', 0, 0 "
            "FROM reconstruction_jobs "
            "JOIN reconstruction_projects "
            "ON reconstruction_projects.id = reconstruction_jobs.reconstruction_project_id "
            "WHERE reconstruction_jobs.status IN ('queued', 'running') "
            "AND (reconstruction_jobs.reconstruction_plan_id IS NULL "
            "OR reconstruction_jobs.reconstruction_mode = 'analysis_only') "
            "AND NOT EXISTS (SELECT 1 FROM processing_operations "
            "WHERE processing_operations.reconstruction_job_id = reconstruction_jobs.id "
            "AND processing_operations.operation_type = 'reconstruction_analysis')"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    if (
        bind.execute(
            sa.text(
                "SELECT 1 FROM processing_operations "
                "WHERE operation_type = 'reconstruction_analysis' LIMIT 1"
            )
        ).first()
        is not None
    ):
        raise RuntimeError("Cannot downgrade while reconstruction analysis operations exist.")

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
