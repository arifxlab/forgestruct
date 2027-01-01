"""let a person allow AI repair for one reconstruction job, and audit that choice

Revision ID: c9d4e7f1a820
Revises: a6c2e84b1d35
Create Date: 2027-01-01 17:30:00.000000

Jobs from before this revision never allowed AI repair, so the default states the truth.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9d4e7f1a820"
down_revision: str | Sequence[str] | None = "a6c2e84b1d35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "security_audit_events"
_CONSTRAINT = "ck_security_audit_events_security_audit_action"
_ACTION = "reconstruction_ai_repair_allowed"
_EARLIER_ACTIONS = (
    "workspace_member_added",
    "workspace_member_role_changed",
    "workspace_member_removed",
    "project_deletion_requested",
    "file_deletion_requested",
    "ai_analysis_requested",
    "user_created",
    "workspace_created",
    "platform_operator_granted",
)


def _allow_actions(actions: Sequence[str]) -> None:
    values = ", ".join(f"'{action}'" for action in actions)
    length = max(len(action) for action in actions)
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(f"ALTER TABLE {_TABLE} ALTER COLUMN action TYPE VARCHAR({length})")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK (action IN ({values}))")


def upgrade() -> None:
    op.add_column(
        "reconstruction_jobs",
        sa.Column("ai_repair_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    _allow_actions((*_EARLIER_ACTIONS, _ACTION))


def downgrade() -> None:
    # Taken before the check, so that no event can be committed between the check and the change.
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(f"SELECT EXISTS (SELECT 1 FROM {_TABLE} WHERE action = '{_ACTION}')")
    ):
        raise RuntimeError(
            "Refusing to downgrade: the audit trail records AI repair consent, and it must not "
            "be changed."
        )
    _allow_actions(_EARLIER_ACTIONS)
    op.drop_column("reconstruction_jobs", "ai_repair_enabled")
