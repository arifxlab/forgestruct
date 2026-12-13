"""add metadata for reusable file transformations

Revision ID: c938f20e6a10
Revises: ab18cd27ef90
Create Date: 2026-12-13 14:43:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c938f20e6a10"
down_revision: str | Sequence[str] | None = "ab18cd27ef90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow CSV requests to share the durable transformation publication path."""

    op.alter_column(
        "xlsx_csv_transformations",
        "worksheet_id",
        existing_type=sa.Uuid(),
        nullable=True,
    )
    op.add_column(
        "xlsx_csv_transformations",
        sa.Column("transformation_identifier", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "xlsx_csv_transformations",
        sa.Column("transformation_options", sa.JSON(), nullable=True),
    )
    op.execute(
        "UPDATE xlsx_csv_transformations "
        "SET transformation_identifier = 'xlsx-to-csv' "
        "WHERE transformation_identifier IS NULL"
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "transformation_identifier",
        existing_type=sa.String(length=100),
        nullable=False,
    )


def downgrade() -> None:
    """Refuse to discard CSV transformation requests during downgrade."""

    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM xlsx_csv_transformations WHERE worksheet_id IS NULL) THEN "
        "RAISE EXCEPTION 'Cannot downgrade while CSV transformation requests exist'; "
        "END IF; END $$"
    )
    op.drop_column("xlsx_csv_transformations", "transformation_options")
    op.drop_column("xlsx_csv_transformations", "transformation_identifier")
    op.alter_column(
        "xlsx_csv_transformations",
        "worksheet_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )