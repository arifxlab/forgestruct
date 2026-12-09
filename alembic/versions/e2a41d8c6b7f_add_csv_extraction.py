"""add CSV extraction persistence

Revision ID: e2a41d8c6b7f
Revises: 4d91c73a8ef2
Create Date: 2026-12-09 14:56:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a41d8c6b7f"
down_revision: str | Sequence[str] | None = "4d91c73a8ef2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add durable CSV extraction results and the CSV processing operation type."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction')",
    )

    op.create_table(
        "csv_extractions",
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("encoding", sa.String(length=32), nullable=False),
        sa.Column("delimiter", sa.String(length=1), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("column_count", sa.Integer(), nullable=False),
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
            "row_count >= 0",
            name=op.f("ck_csv_extractions_row_count_non_negative"),
        ),
        sa.CheckConstraint(
            "column_count >= 0",
            name=op.f("ck_csv_extractions_column_count_non_negative"),
        ),
        sa.CheckConstraint(
            "length(encoding) > 0",
            name=op.f("ck_csv_extractions_encoding_not_empty"),
        ),
        sa.CheckConstraint(
            "length(delimiter) = 1",
            name=op.f("ck_csv_extractions_delimiter_single_character"),
        ),
        sa.ForeignKeyConstraint(
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_csv_extractions_file_asset_id_file_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            name=op.f("fk_csv_extractions_processing_operation_id_processing_operations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_csv_extractions")),
        sa.UniqueConstraint("file_asset_id", name="uq_csv_extractions_file_asset_id"),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_csv_extractions_processing_operation_id",
        ),
    )
    op.create_table(
        "csv_extraction_rows",
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("cells", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "sequence_number > 0",
            name=op.f("ck_csv_extraction_rows_sequence_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["csv_extractions.id"],
            name=op.f("fk_csv_extraction_rows_extraction_id_csv_extractions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_csv_extraction_rows")),
        sa.UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_csv_extraction_rows_extraction_sequence",
        ),
    )


def downgrade() -> None:
    """Remove CSV extraction results and restore the processing operation constraint."""

    op.drop_table("csv_extraction_rows")
    op.drop_table("csv_extractions")
    op.execute("DELETE FROM processing_operations WHERE operation_type = 'csv_extraction'")
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation')",
    )
