"""add durable AI analysis operations

Revision ID: c8d41e7f2a90
Revises: 7a34d9c2e501
Create Date: 2026-12-15 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c8d41e7f2a90"
down_revision: str | Sequence[str] | None = "7a34d9c2e501"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE processing_operations "
        "DROP CONSTRAINT IF EXISTS ck_processing_operations_processing_operation_type"
    )
    op.execute(
        "ALTER TABLE processing_operations DROP CONSTRAINT IF EXISTS processing_operation_type"
    )
    op.create_check_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'txt_extraction', "
        "'project_inventory', 'ai_analysis', 'file_purge')",
    )
    op.create_table(
        "ai_analyses",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_type", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("context_sha256", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("usage", sa.JSON(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "analysis_type IN ('file_intelligence', 'project_intelligence', 'reconstruction_plan')",
            name=op.f("ck_ai_analyses_analysis_type_valid"),
        ),
        sa.CheckConstraint(
            "length(request_fingerprint) = 64",
            name=op.f("ck_ai_analyses_fingerprint_length_valid"),
        ),
        sa.CheckConstraint(
            "context_sha256 IS NULL OR length(context_sha256) = 64",
            name=op.f("ck_ai_analyses_context_sha256_length_valid"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_analyses")),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_ai_analyses_processing_operation_id",
        ),
        sa.UniqueConstraint(
            "project_id",
            "idempotency_key",
            name="uq_ai_analyses_project_idempotency",
        ),
    )
    op.create_index(
        "ix_ai_analyses_project_created_at",
        "ai_analyses",
        ["project_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_ai_analyses_sources_gin",
        "ai_analyses",
        ["sources"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_ai_analyses_sources_gin", table_name="ai_analyses")
    op.drop_index("ix_ai_analyses_project_created_at", table_name="ai_analyses")
    op.drop_table("ai_analyses")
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
        "'project_inventory', 'file_purge')",
    )
