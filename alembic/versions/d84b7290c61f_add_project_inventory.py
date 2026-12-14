"""add secure project inventory persistence

Revision ID: d84b7290c61f
Revises: c938f20e6a10
Create Date: 2026-12-14 12:17:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d84b7290c61f"
down_revision: str | Sequence[str] | None = "c938f20e6a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Persist inventory provenance and permit its durable operation type."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'project_inventory', 'file_purge')",
    )
    op.create_table(
        "project_inventories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_format", sa.String(length=16), nullable=False),
        sa.Column("inventory_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("entries", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("length(source_sha256) = 64", name="source_sha256_length_valid"),
        sa.CheckConstraint(
            "length(inventory_sha256) = 64",
            name="inventory_sha256_length_valid",
        ),
        sa.CheckConstraint("source_format IN ('file', 'zip')", name="source_format_valid"),
        sa.CheckConstraint("file_count >= 0", name="file_count_non_negative"),
        sa.CheckConstraint("total_bytes >= 0", name="total_bytes_non_negative"),
        sa.ForeignKeyConstraint(["file_asset_id"], ["file_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_inventories")),
        sa.UniqueConstraint("file_asset_id", name="uq_project_inventories_file_asset_id"),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_project_inventories_processing_operation_id",
        ),
    )


def downgrade() -> None:
    """Remove project inventory rows and restore the prior operation constraint."""

    op.drop_table("project_inventories")
    op.execute(
        "DELETE FROM processing_operations WHERE operation_type = 'project_inventory'"
    )
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'file_purge')",
    )