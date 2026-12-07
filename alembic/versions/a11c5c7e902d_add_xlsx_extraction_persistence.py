"""add XLSX extraction persistence

Revision ID: a11c5c7e902d
Revises: 3e7268d45f91
Create Date: 2026-12-07 22:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "a11c5c7e902d"
down_revision: str | Sequence[str] | None = "3e7268d45f91"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add normalized XLSX extraction tables and the XLSX operation type."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction')",
    )

    op.create_table(
        "xlsx_extractions",
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("creator", sa.Text(), nullable=True),
        sa.Column("workbook_created_at", sa.Text(), nullable=True),
        sa.Column("workbook_modified_at", sa.Text(), nullable=True),
        sa.Column("date_system", sa.Text(), nullable=False),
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
            "date_system IN ('1900', '1904')", name=op.f("ck_xlsx_extractions_date_system_valid")
        ),
        sa.ForeignKeyConstraint(
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_xlsx_extractions_file_asset_id_file_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_xlsx_extractions")),
        sa.UniqueConstraint("file_asset_id", name="uq_xlsx_extractions_file_asset_id"),
    )
    op.create_table(
        "xlsx_extraction_worksheets",
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("visibility", sa.Text(), nullable=False),
        sa.Column("min_row", sa.Integer(), nullable=True),
        sa.Column("max_row", sa.Integer(), nullable=True),
        sa.Column("min_column", sa.Integer(), nullable=True),
        sa.Column("max_column", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "ordinal >= 0", name=op.f("ck_xlsx_extraction_worksheets_ordinal_non_negative")
        ),
        sa.CheckConstraint(
            "visibility IN ('visible', 'hidden', 'veryHidden')",
            name=op.f("ck_xlsx_extraction_worksheets_visibility_valid"),
        ),
        sa.CheckConstraint(
            "(min_row IS NULL AND max_row IS NULL AND min_column IS NULL AND max_column IS NULL) "
            "OR (min_row > 0 AND max_row >= min_row AND min_column > 0 "
            "AND max_column >= min_column)",
            name=op.f("ck_xlsx_extraction_worksheets_bounds_consistent"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["xlsx_extractions.id"],
            name=op.f("fk_xlsx_extraction_worksheets_extraction_id_xlsx_extractions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_xlsx_extraction_worksheets")),
        sa.UniqueConstraint(
            "extraction_id",
            "ordinal",
            name="uq_xlsx_extraction_worksheets_extraction_ordinal",
        ),
    )
    op.create_index(
        op.f("ix_xlsx_extraction_worksheets_extraction_id"),
        "xlsx_extraction_worksheets",
        ["extraction_id"],
        unique=False,
    )
    op.create_table(
        "xlsx_extraction_cells",
        sa.Column("worksheet_id", sa.Uuid(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("column_index", sa.Integer(), nullable=False),
        sa.Column("coordinate", sa.Text(), nullable=False),
        sa.Column("value_type", sa.Text(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("formula", sa.Text(), nullable=True),
        sa.Column("cached_value_type", sa.Text(), nullable=True),
        sa.Column("cached_value", sa.JSON(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "row_index > 0", name=op.f("ck_xlsx_extraction_cells_row_index_positive")
        ),
        sa.CheckConstraint(
            "column_index > 0",
            name=op.f("ck_xlsx_extraction_cells_column_index_positive"),
        ),
        sa.CheckConstraint(
            "value_type IN ('string', 'number', 'boolean', 'error', 'date', 'datetime', "
            "'time', 'formula')",
            name=op.f("ck_xlsx_extraction_cells_value_type_valid"),
        ),
        sa.CheckConstraint(
            "(value_type = 'formula' AND value IS NULL) "
            "OR (value_type <> 'formula' AND formula IS NULL AND value IS NOT NULL)",
            name=op.f("ck_xlsx_extraction_cells_formula_value_consistent"),
        ),
        sa.CheckConstraint(
            "(cached_value_type IS NULL AND cached_value IS NULL) "
            "OR (value_type = 'formula' AND cached_value_type IS NOT NULL "
            "AND cached_value IS NOT NULL)",
            name=op.f("ck_xlsx_extraction_cells_cached_value_consistent"),
        ),
        sa.ForeignKeyConstraint(
            ["worksheet_id"],
            ["xlsx_extraction_worksheets.id"],
            name=op.f("fk_xlsx_extraction_cells_worksheet_id_xlsx_extraction_worksheets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_xlsx_extraction_cells")),
        sa.UniqueConstraint(
            "worksheet_id",
            "row_index",
            "column_index",
            name="uq_xlsx_extraction_cells_worksheet_coordinate",
        ),
    )
    op.create_index(
        op.f("ix_xlsx_extraction_cells_worksheet_id"),
        "xlsx_extraction_cells",
        ["worksheet_id"],
        unique=False,
    )


def downgrade() -> None:
    """Refuse data loss before removing XLSX results and operation history."""

    if context.get_context().as_sql:
        raise RuntimeError("XLSX downgrade requires an online data-loss preflight.")
    bind = op.get_bind()
    xlsx_operations: int = bind.execute(
        sa.text(
            "SELECT count(*) FROM processing_operations WHERE operation_type = 'xlsx_extraction'"
        )
    ).scalar_one()
    xlsx_results: int = bind.execute(sa.text("SELECT count(*) FROM xlsx_extractions")).scalar_one()
    if xlsx_operations or xlsx_results:
        raise RuntimeError(
            "Cannot downgrade XLSX extraction while XLSX operation history or results exist; "
            "export and remove them through an approved retention procedure first."
        )

    op.drop_index(
        op.f("ix_xlsx_extraction_cells_worksheet_id"),
        table_name="xlsx_extraction_cells",
    )
    op.drop_table("xlsx_extraction_cells")
    op.drop_index(
        op.f("ix_xlsx_extraction_worksheets_extraction_id"),
        table_name="xlsx_extraction_worksheets",
    )
    op.drop_table("xlsx_extraction_worksheets")
    op.drop_table("xlsx_extractions")

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction')",
    )
