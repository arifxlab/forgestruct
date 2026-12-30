"""enforce the operator reason in any database locale

Revision ID: d3a81f5c2e47
Revises: b6e2c94d1f70
Create Date: 2026-12-30 16:00:00.000000

Revision b6e2c94d1f70 existed without this constraint and later with one that depended on the
database locale. This revision brings a database with either form, or a fresh one, to one rule.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d3a81f5c2e47"
down_revision: str | Sequence[str] | None = "b6e2c94d1f70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "processing_operation_events"
_CONSTRAINT = "ck_processing_operation_events_operator_reason_present"
# Listed one by one: which characters [[:space:]] or \s match depends on the database locale.
_WHITESPACE = (
    r"\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0\u1680"
    r"\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    r"\u2028\u2029\u202f\u205f\u3000"
)
_RULE = (
    "actor_type <> 'operator' OR "
    f"(reason IS NOT NULL AND octet_length(btrim(reason, E'{_WHITESPACE}')) > 0)"
)


def upgrade() -> None:
    op.execute(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CONSTRAINT}")
    # NOT VALID applies the rule to every new row without judging the stored ones. The history is
    # append-only, so an event recorded with a blank reason before this revision stays as it is.
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_RULE}) NOT VALID")
    op.execute(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM {_TABLE} WHERE NOT ({_RULE})) THEN "
        f"ALTER TABLE {_TABLE} VALIDATE CONSTRAINT {_CONSTRAINT}; "
        "ELSE RAISE NOTICE 'Kept earlier operator events without a usable reason.'; "
        "END IF; END $$"
    )


def downgrade() -> None:
    """Keep the constraint, and with it every event.

    The previous revision works with the stricter rule. Restoring its own form would weaken the
    rule for no benefit, and upgrading again replaces the constraint in any case.
    """
