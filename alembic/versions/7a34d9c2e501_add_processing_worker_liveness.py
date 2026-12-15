"""add worker process liveness registry

Revision ID: 7a34d9c2e501
Revises: f0e2d17c8a9b
Create Date: 2026-12-15 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7a34d9c2e501"
down_revision: str | Sequence[str] | None = "f0e2d17c8a9b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "file_registration_operations",
        sa.Column("recovery_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "file_registration_operations",
        sa.Column("last_recovered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_file_registration_operations_recovery_count_non_negative"),
        "file_registration_operations",
        "recovery_count >= 0",
    )
    op.create_table(
        "worker_processes",
        sa.Column("worker_id", sa.String(length=36), nullable=False),
        sa.Column("worker_type", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('starting', 'ready', 'stopping', 'stopped')",
            name=op.f("ck_worker_processes_state_valid"),
        ),
        sa.CheckConstraint(
            "worker_type IN ('registration', 'processing')",
            name=op.f("ck_worker_processes_worker_type_valid"),
        ),
        sa.PrimaryKeyConstraint("worker_id", name=op.f("pk_worker_processes")),
    )
    op.create_index(
        "ix_worker_processes_type_state_heartbeat",
        "worker_processes",
        ["worker_type", "state", "heartbeat_at"],
    )
    op.create_index(
        "ix_worker_processes_heartbeat_at",
        "worker_processes",
        ["heartbeat_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_worker_processes_heartbeat_at", table_name="worker_processes")
    op.drop_index("ix_worker_processes_type_state_heartbeat", table_name="worker_processes")
    op.drop_table("worker_processes")
    op.drop_constraint(
        op.f("ck_file_registration_operations_recovery_count_non_negative"),
        "file_registration_operations",
        type_="check",
    )
    op.drop_column("file_registration_operations", "last_recovered_at")
    op.drop_column("file_registration_operations", "recovery_count")
