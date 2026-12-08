"""add XLSX CSV transformation requests

Revision ID: 2a63bdf5e411
Revises: a11c5c7e902d
Create Date: 2026-12-08 12:26:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2a63bdf5e411"
down_revision: str | Sequence[str] | None = "a11c5c7e902d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add durable worksheet transformation requests and operation identity."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=15),
        type_=sa.String(length=23),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation')",
    )

    op.drop_constraint(
        "uq_processing_operations_file_asset_type",
        "processing_operations",
        type_="unique",
    )
    op.add_column(
        "processing_operations",
        sa.Column(
            "operation_key",
            sa.String(length=255),
            server_default="default",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "operation_key_not_blank",
        "processing_operations",
        "length(trim(operation_key)) > 0",
    )
    op.create_unique_constraint(
        "uq_processing_operations_file_asset_type_key",
        "processing_operations",
        ["file_asset_id", "operation_type", "operation_key"],
    )

    op.create_table(
        "xlsx_csv_transformations",
        sa.Column("source_file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("worksheet_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("output_file_asset_id", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["source_file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_xlsx_csv_transformations_source_file_asset_id_file_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["worksheet_id"],
            ["xlsx_extraction_worksheets.id"],
            name=op.f("fk_xlsx_csv_transformations_worksheet_id_xlsx_extraction_worksheets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            name=op.f("fk_xlsx_csv_transformations_processing_operation_id_processing_operations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["output_file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_xlsx_csv_transformations_output_file_asset_id_file_assets"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "length(trim(idempotency_key)) > 0",
            name=op.f("ck_xlsx_csv_transformations_idempotency_key_not_blank"),
        ),
        sa.CheckConstraint(
            "output_file_asset_id IS NULL OR output_file_asset_id <> source_file_asset_id",
            name=op.f("ck_xlsx_csv_transformations_output_asset_differs_from_source"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_xlsx_csv_transformations")),
        sa.UniqueConstraint(
            "idempotency_key",
            name="uq_xlsx_csv_transformations_idempotency_key",
        ),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_xlsx_csv_transformations_processing_operation_id",
        ),
        sa.UniqueConstraint(
            "output_file_asset_id",
            name="uq_xlsx_csv_transformations_output_file_asset_id",
        ),
    )
    op.create_index(
        op.f("ix_xlsx_csv_transformations_source_file_asset_id"),
        "xlsx_csv_transformations",
        ["source_file_asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_xlsx_csv_transformations_worksheet_id"),
        "xlsx_csv_transformations",
        ["worksheet_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove worksheet transformation requests and restore operation identity."""

    op.drop_index(
        op.f("ix_xlsx_csv_transformations_worksheet_id"),
        table_name="xlsx_csv_transformations",
    )
    op.drop_index(
        op.f("ix_xlsx_csv_transformations_source_file_asset_id"),
        table_name="xlsx_csv_transformations",
    )
    op.drop_table("xlsx_csv_transformations")

    op.execute("DELETE FROM processing_operations WHERE operation_type = 'xlsx_csv_transformation'")
    op.drop_constraint(
        "uq_processing_operations_file_asset_type_key",
        "processing_operations",
        type_="unique",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_operation_key_not_blank"),
        "processing_operations",
        type_="check",
    )
    op.drop_column("processing_operations", "operation_key")
    op.create_unique_constraint(
        "uq_processing_operations_file_asset_type",
        "processing_operations",
        ["file_asset_id", "operation_type"],
    )

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=23),
        type_=sa.String(length=15),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction')",
    )
