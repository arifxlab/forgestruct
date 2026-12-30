"""add append-only processing operation events

Revision ID: b6e2c94d1f70
Revises: a7d3f05b91ce
Create Date: 2026-12-30 09:00:00.000000

Retries and recoveries before this revision were not recorded, so there is nothing to backfill.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b6e2c94d1f70"
down_revision: str | Sequence[str] | None = "a7d3f05b91ce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "processing_operation_events"
_OPERATION_TYPES = (
    "pdf_extraction",
    "docx_extraction",
    "xlsx_extraction",
    "xlsx_csv_transformation",
    "csv_extraction",
    "txt_extraction",
    "project_inventory",
    "ai_analysis",
    "file_purge",
    "project_purge",
    "reconstruction_analysis",
    "reconstruction_generation",
    "reconstruction_validation",
    "reconstruction_packaging",
    "modernization_analysis",
)
_STATUSES = (
    "pending",
    "processing",
    "retry_wait",
    "completed",
    "failed",
    "needs_attention",
    "cancelled",
)


def _enum(values: Sequence[str], name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "operation_type", _enum(_OPERATION_TYPES, "event_operation_type"), nullable=False
        ),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("file_asset_id", sa.Uuid(), nullable=True),
        sa.Column("actor_type", _enum(("operator", "system"), "event_actor_type"), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "action",
            _enum(
                (
                    "retry_requested",
                    "recovery_requested",
                    "lease_reclaimed",
                    "attempts_exhausted",
                ),
                "event_action",
            ),
            nullable=False,
        ),
        sa.Column("previous_status", _enum(_STATUSES, "event_previous_status"), nullable=False),
        sa.Column("new_status", _enum(_STATUSES, "event_new_status"), nullable=False),
        sa.Column("previous_lease_generation", sa.Integer(), nullable=False),
        sa.Column("new_lease_generation", sa.Integer(), nullable=False),
        sa.Column("previous_lease_owner", sa.String(255), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(actor_type = 'operator') = (actor_user_id IS NOT NULL)",
            name="operator_identified",
        ),
        sa.CheckConstraint(
            "(actor_type = 'operator') = (action IN ('retry_requested', 'recovery_requested'))",
            name="action_matches_actor",
        ),
        sa.CheckConstraint(
            "actor_type <> 'operator' OR (reason IS NOT NULL AND reason ~ '[^[:space:]]')",
            name="operator_reason_present",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(f"ix_{_TABLE}_operation_created", _TABLE, ["operation_id", "created_at"])
    op.create_index(f"ix_{_TABLE}_project_created", _TABLE, ["project_id", "created_at"])
    op.create_index(f"ix_{_TABLE}_created_at", _TABLE, ["created_at"])

    op.execute(
        "CREATE FUNCTION prevent_processing_operation_event_mutation() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN "
        "RAISE EXCEPTION 'processing operation events are append-only'; END; $$"
    )
    op.execute(
        f"CREATE TRIGGER {_TABLE}_append_only BEFORE UPDATE OR DELETE ON {_TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION prevent_processing_operation_event_mutation()"
    )
    op.execute(
        f"CREATE TRIGGER {_TABLE}_no_truncate BEFORE TRUNCATE ON {_TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION prevent_processing_operation_event_mutation()"
    )


def downgrade() -> None:
    # Taken before the check, so that no event can be committed between the check and the drop.
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {_TABLE})")):
        raise RuntimeError(
            "Refusing to drop recorded processing operation events. Export them, then drop the "
            "table deliberately."
        )
    op.drop_table(_TABLE)
    op.execute("DROP FUNCTION prevent_processing_operation_event_mutation()")
