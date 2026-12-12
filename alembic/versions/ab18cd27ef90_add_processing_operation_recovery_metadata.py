"""add processing operation recovery metadata

Revision ID: ab18cd27ef90
Revises: e512ad80c7f4
Create Date: 2026-12-12 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ab18cd27ef90"
down_revision: str | Sequence[str] | None = "e512ad80c7f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "processing_operations",
        sa.Column("recovery_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "processing_operations",
        sa.Column("last_recovered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "recovery_count_non_negative",
        "processing_operations",
        "recovery_count >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("recovery_count_non_negative", "processing_operations", type_="check")
    op.drop_column("processing_operations", "last_recovered_at")
    op.drop_column("processing_operations", "recovery_count")
