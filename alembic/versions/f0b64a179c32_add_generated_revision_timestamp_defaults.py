"""align generated revision timestamp server defaults"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0b64a179c32"
down_revision: str | Sequence[str] | None = "e9c2a3715f04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column_name in ("created_at", "updated_at"):
        op.alter_column(
            "generated_project_revisions",
            column_name,
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            server_default=sa.func.now(),
        )


def downgrade() -> None:
    for column_name in ("created_at", "updated_at"):
        op.alter_column(
            "generated_project_revisions",
            column_name,
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            server_default=None,
        )
