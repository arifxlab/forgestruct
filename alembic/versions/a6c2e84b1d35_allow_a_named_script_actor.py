"""allow an administration script event to name the person who ran the script

Revision ID: a6c2e84b1d35
Revises: f3a9c15d7e20
Create Date: 2026-12-30 22:30:00.000000

A user event still needs its user. Every event that the old rule accepted passes the new one.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6c2e84b1d35"
down_revision: str | Sequence[str] | None = "f3a9c15d7e20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "security_audit_events"
_CONSTRAINT = "ck_security_audit_events_user_identified"


def _replace_rule(rule: str) -> None:
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({rule})")


def upgrade() -> None:
    _replace_rule("actor_type <> 'user' OR actor_user_id IS NOT NULL")


def downgrade() -> None:
    # Taken before the check, so that no event can be committed between the check and the change.
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text(
            f"SELECT EXISTS (SELECT 1 FROM {_TABLE} "
            "WHERE actor_type <> 'user' AND actor_user_id IS NOT NULL)"
        )
    ):
        raise RuntimeError(
            "Refusing to downgrade: script events that name a person do not fit the old rule, "
            "and the audit trail must not be changed."
        )
    _replace_rule("(actor_type = 'user') = (actor_user_id IS NOT NULL)")
