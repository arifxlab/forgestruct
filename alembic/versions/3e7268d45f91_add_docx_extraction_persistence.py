"""add DOCX extraction persistence

Revision ID: 3e7268d45f91
Revises: c3f1978a4d21
Create Date: 2026-12-07 16:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3e7268d45f91"
down_revision: str | Sequence[str] | None = "c3f1978a4d21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add DOCX result tables and allow DOCX processing operations."""

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=14),
        type_=sa.String(length=15),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction')",
    )

    op.create_table(
        "docx_extractions",
        sa.Column("file_asset_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("keywords", sa.Text(), nullable=True),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column("category", sa.Text(), nullable=True),
        sa.Column("content_status", sa.Text(), nullable=True),
        sa.Column("identifier", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("last_modified_by", sa.Text(), nullable=True),
        sa.Column("last_printed", sa.Text(), nullable=True),
        sa.Column("document_created_at", sa.Text(), nullable=True),
        sa.Column("document_modified_at", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.Column("version", sa.Text(), nullable=True),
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
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_docx_extractions_file_asset_id_file_assets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_docx_extractions")),
        sa.UniqueConstraint("file_asset_id", name="uq_docx_extractions_file_asset_id"),
    )
    op.create_table(
        "docx_extraction_blocks",
        sa.Column("extraction_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.Text(), nullable=False),
        sa.Column("style", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("table_data", sa.JSON(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "sequence_number >= 0",
            name=op.f("ck_docx_extraction_blocks_sequence_number_non_negative"),
        ),
        sa.CheckConstraint(
            "block_type IN ('paragraph', 'heading', 'table')",
            name=op.f("ck_docx_extraction_blocks_block_type_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["docx_extractions.id"],
            name=op.f("fk_docx_extraction_blocks_extraction_id_docx_extractions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_docx_extraction_blocks")),
        sa.UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_docx_extraction_blocks_extraction_sequence",
        ),
    )
    op.create_index(
        op.f("ix_docx_extraction_blocks_extraction_id"),
        "docx_extraction_blocks",
        ["extraction_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove DOCX result tables and restore the PDF-only operation constraint."""

    op.drop_index(
        op.f("ix_docx_extraction_blocks_extraction_id"),
        table_name="docx_extraction_blocks",
    )
    op.drop_table("docx_extraction_blocks")
    op.drop_table("docx_extractions")

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.alter_column(
        "processing_operations",
        "operation_type",
        existing_type=sa.String(length=15),
        type_=sa.String(length=14),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type = 'pdf_extraction'",
    )
