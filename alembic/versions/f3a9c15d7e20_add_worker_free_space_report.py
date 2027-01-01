"""add the free-space report of a worker

Revision ID: f3a9c15d7e20
Revises: e8b47d2c6a19
Create Date: 2026-12-30 22:00:00.000000

The column is nullable, so old workers keep running and count as not having reported.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3a9c15d7e20"
down_revision: str | Sequence[str] | None = "e8b47d2c6a19"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("worker_processes", sa.Column("has_free_space", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_processes", "has_free_space")
