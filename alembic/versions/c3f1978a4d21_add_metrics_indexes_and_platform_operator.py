"""add metrics indexes and platform operator capability

Downgrade warning: this revision removes all platform-operator grants and the
metrics indexes. Export the operator account/grant list before downgrading.

Revision ID: c3f1978a4d21
Revises: 9b20f81d3a6c
Create Date: 2026-12-05 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3f1978a4d21"
down_revision: str | Sequence[str] | None = "9b20f81d3a6c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "is_platform_operator",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_file_registration_operations_created_at",
        "file_registration_operations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_processing_operations_created_at",
        "processing_operations",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_processing_operations_created_at",
        table_name="processing_operations",
    )
    op.drop_index(
        "ix_file_registration_operations_created_at",
        table_name="file_registration_operations",
    )
    op.drop_column("users", "is_platform_operator")
