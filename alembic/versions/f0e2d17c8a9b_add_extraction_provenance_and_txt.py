"""add extraction provenance and plain-text results

Revision ID: f0e2d17c8a9b
Revises: d84b7290c61f
Create Date: 2026-12-14 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0e2d17c8a9b"
down_revision: str | Sequence[str] | None = "d84b7290c61f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_OPERATION_TYPES = (
    "'pdf_extraction', 'docx_extraction', 'xlsx_extraction', 'xlsx_csv_transformation', "
    "'csv_extraction', 'txt_extraction', 'project_inventory', 'file_purge'"
)


def upgrade() -> None:
    """Add versioned source provenance and durable TXT extraction storage."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        f"operation_type IN ({_OPERATION_TYPES})",
    )

    extraction_operations = {
        "pdf_extractions": "pdf_extraction",
        "docx_extractions": "docx_extraction",
        "xlsx_extractions": "xlsx_extraction",
    }
    for table_name, operation_type in extraction_operations.items():
        op.add_column(table_name, sa.Column("processing_operation_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_{table_name}_processing_operation_id",
            table_name,
            "processing_operations",
            ["processing_operation_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_unique_constraint(
            f"uq_{table_name}_processing_operation_id",
            table_name,
            ["processing_operation_id"],
        )
        op.add_column(table_name, sa.Column("source_sha256", sa.String(length=64), nullable=True))
        op.add_column(
            table_name,
            sa.Column(
                "extractor_version",
                sa.String(length=32),
                server_default="legacy",
                nullable=False,
            ),
        )
        op.execute(
            sa.text(
                f"UPDATE {table_name} AS extraction "
                "SET source_sha256 = asset.sha256 "
                "FROM file_assets AS asset "
                "WHERE asset.id = extraction.file_asset_id AND asset.sha256 IS NOT NULL"
            )
        )
        op.execute(
            sa.text(
                f"UPDATE {table_name} AS extraction "
                "SET processing_operation_id = operation.id "
                "FROM processing_operations AS operation "
                "WHERE operation.id = ("
                "SELECT candidate.id FROM processing_operations AS candidate "
                "WHERE candidate.file_asset_id = extraction.file_asset_id "
                "AND candidate.status = 'completed' "
                f"AND candidate.operation_type = '{operation_type}' "
                "ORDER BY candidate.created_at DESC, candidate.id DESC LIMIT 1)"
            )
        )

    for table_name in ("csv_extractions",):
        op.add_column(table_name, sa.Column("source_sha256", sa.String(length=64), nullable=True))
        op.add_column(
            table_name,
            sa.Column(
                "extractor_version",
                sa.String(length=32),
                server_default="legacy",
                nullable=False,
            ),
        )
        op.execute(
            sa.text(
                f"UPDATE {table_name} AS extraction "
                "SET source_sha256 = asset.sha256 "
                "FROM file_assets AS asset "
                "WHERE asset.id = extraction.file_asset_id AND asset.sha256 IS NOT NULL"
            )
        )

    op.create_table(
        "txt_extractions",
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("processing_operation_id", sa.Uuid(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "extractor_version",
            sa.String(length=32),
            server_default="legacy",
            nullable=False,
        ),
        sa.Column("encoding", sa.Text(), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("character_count", sa.Integer(), nullable=False),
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
            "line_count >= 0",
            name=op.f("ck_txt_extractions_line_count_non_negative"),
        ),
        sa.CheckConstraint(
            "character_count >= 0",
            name=op.f("ck_txt_extractions_character_count_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_txt_extractions_file_asset_id_file_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["processing_operation_id"],
            ["processing_operations.id"],
            name=op.f("fk_txt_extractions_processing_operation_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_txt_extractions")),
        sa.UniqueConstraint("file_asset_id", name="uq_txt_extractions_file_asset_id"),
        sa.UniqueConstraint(
            "processing_operation_id",
            name="uq_txt_extractions_processing_operation_id",
        ),
    )
    op.create_table(
        "txt_extraction_lines",
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "sequence_number > 0",
            name=op.f("ck_txt_extraction_lines_sequence_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["txt_extractions.id"],
            name=op.f("fk_txt_extraction_lines_extraction_id_txt_extractions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_txt_extraction_lines")),
        sa.UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_txt_extraction_lines_extraction_sequence",
        ),
    )
    op.create_index(
        op.f("ix_txt_extraction_lines_extraction_id"),
        "txt_extraction_lines",
        ["extraction_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove TXT extraction data and restore the prior processing operation types."""

    op.drop_index(op.f("ix_txt_extraction_lines_extraction_id"), table_name="txt_extraction_lines")
    op.drop_table("txt_extraction_lines")
    op.drop_table("txt_extractions")

    for table_name in ("csv_extractions",):
        op.drop_column(table_name, "extractor_version")
        op.drop_column(table_name, "source_sha256")

    for table_name in ("pdf_extractions", "docx_extractions", "xlsx_extractions"):
        op.drop_constraint(f"uq_{table_name}_processing_operation_id", table_name, type_="unique")
        op.drop_constraint(
            f"fk_{table_name}_processing_operation_id",
            table_name,
            type_="foreignkey",
        )
        op.drop_column(table_name, "extractor_version")
        op.drop_column(table_name, "source_sha256")
        op.drop_column(table_name, "processing_operation_id")

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.execute("DELETE FROM processing_operations WHERE operation_type = 'txt_extraction'")
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'project_inventory', 'file_purge')",
    )
