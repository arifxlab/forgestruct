"""add append-only security audit events

Revision ID: e8b47d2c6a19
Revises: d3a81f5c2e47
Create Date: 2026-12-30 20:00:00.000000

Changes before this revision were not recorded, so there is nothing to backfill.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8b47d2c6a19"
down_revision: str | Sequence[str] | None = "d3a81f5c2e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "security_audit_events"
_ACTIONS = (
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
_ROLES = ("owner", "admin", "member", "viewer")


def _enum(values: Sequence[str], name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("action", _enum(_ACTIONS, "security_audit_action"), nullable=False),
        sa.Column(
            "actor_type",
            _enum(("user", "administration_script"), "security_audit_actor_type"),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("file_asset_id", sa.Uuid(), nullable=True),
        sa.Column("target_user_id", sa.Uuid(), nullable=True),
        sa.Column("previous_role", _enum(_ROLES, "security_audit_previous_role"), nullable=True),
        sa.Column("new_role", _enum(_ROLES, "security_audit_new_role"), nullable=True),
        sa.Column("request_id", sa.String(36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(actor_type = 'user') = (actor_user_id IS NOT NULL)", name="user_identified"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(f"ix_{_TABLE}_created_at", _TABLE, ["created_at"])
    op.create_index(f"ix_{_TABLE}_workspace_created", _TABLE, ["workspace_id", "created_at"])
    op.create_index(f"ix_{_TABLE}_actor_created", _TABLE, ["actor_user_id", "created_at"])

    op.execute(
        "CREATE FUNCTION prevent_security_audit_event_mutation() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN "
        "RAISE EXCEPTION 'security audit events are append-only'; END; $$"
    )
    op.execute(
        f"CREATE TRIGGER {_TABLE}_append_only BEFORE UPDATE OR DELETE ON {_TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION prevent_security_audit_event_mutation()"
    )
    op.execute(
        f"CREATE TRIGGER {_TABLE}_no_truncate BEFORE TRUNCATE ON {_TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION prevent_security_audit_event_mutation()"
    )


def downgrade() -> None:
    # Taken before the check, so that no event can be committed between the check and the drop.
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {_TABLE})")):
        raise RuntimeError(
            "Refusing to drop recorded security audit events. Export them, then empty the table "
            "deliberately and downgrade again."
        )
    op.drop_table(_TABLE)
    op.execute("DROP FUNCTION prevent_security_audit_event_mutation()")
