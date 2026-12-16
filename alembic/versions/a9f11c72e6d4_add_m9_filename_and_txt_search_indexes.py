"""add filename and plain-text full-text search indexes

Revision ID: a9f11c72e6d4
Revises: c8d41e7f2a90
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9f11c72e6d4"
down_revision: str | Sequence[str] | None = "c8d41e7f2a90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Index plain-text extraction lines and registered filenames for FTS."""

    op.create_index(
        "ix_txt_extraction_lines_search_vector",
        "txt_extraction_lines",
        [sa.text("to_tsvector('simple', text)")],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_file_assets_filename_search_vector",
        "file_assets",
        [
            sa.text(
                "to_tsvector('simple', regexp_replace("
                "original_filename, '[^[:alnum:]]+', ' ', 'g'))"
            )
        ],
        postgresql_using="gin",
    )


def downgrade() -> None:
    """Drop the M9 filename and plain-text FTS indexes."""

    op.drop_index("ix_file_assets_filename_search_vector", table_name="file_assets")
    op.drop_index("ix_txt_extraction_lines_search_vector", table_name="txt_extraction_lines")
