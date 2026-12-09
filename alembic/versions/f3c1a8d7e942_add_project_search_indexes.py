"""add PostgreSQL full-text search indexes

Revision ID: f3c1a8d7e942
Revises: e2a41d8c6b7f
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3c1a8d7e942"
down_revision: str | Sequence[str] | None = "e2a41d8c6b7f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_pdf_extraction_pages_search_vector",
        "pdf_extraction_pages",
        [sa.text("to_tsvector('simple', text)")],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_docx_extraction_blocks_search_vector",
        "docx_extraction_blocks",
        [
            sa.text(
                "to_tsvector('simple', coalesce(text, '') || ' ' "
                "|| coalesce(CAST(table_data AS TEXT), ''))"
            )
        ],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_xlsx_extraction_cells_search_vector",
        "xlsx_extraction_cells",
        [
            sa.text(
                "to_tsvector('simple', coalesce(CAST(value AS TEXT), '') || ' ' "
                "|| coalesce(formula, '') || ' ' "
                "|| coalesce(CAST(cached_value AS TEXT), ''))"
            )
        ],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_csv_extraction_rows_search_vector",
        "csv_extraction_rows",
        [sa.text("to_tsvector('simple', CAST(cells AS TEXT))")],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_csv_extraction_rows_search_vector", table_name="csv_extraction_rows")
    op.drop_index("ix_xlsx_extraction_cells_search_vector", table_name="xlsx_extraction_cells")
    op.drop_index("ix_docx_extraction_blocks_search_vector", table_name="docx_extraction_blocks")
    op.drop_index("ix_pdf_extraction_pages_search_vector", table_name="pdf_extraction_pages")