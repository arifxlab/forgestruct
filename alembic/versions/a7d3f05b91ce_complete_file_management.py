"""add recovery, inspection, quarantine, batch and reconciliation records

Revision ID: a7d3f05b91ce
Revises: c4e8a7d15b92
Create Date: 2026-12-28 20:00:00.000000

Existing rows keep every value. They get scan_status = not_scanned and no detected format,
because nothing inspected their content.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3f05b91ce"
down_revision: str | Sequence[str] | None = "c4e8a7d15b92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REGISTRATION_STATUSES = (
    "pending",
    "processing",
    "retry_wait",
    "completed",
    "failed",
    "needs_attention",
)
_BATCH_STATUSES = ("pending", "processing", "completed", "failed")
_ASSET_STATUSES = ("registered", "available", "failed", "deleted")
_INSPECTED_TABLES = ("file_registration_operations", "file_assets")
_OBJECT_KINDS = (
    "persistent_storage",
    "staging_ready",
    "staging_incoming",
    "storage_temporary",
    "staging_temporary",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition)


def _set_statuses(
    registration: Sequence[str], batch: Sequence[str], asset: Sequence[str], closed: str
) -> None:
    _replace_check(
        "file_registration_operations", "file_registration_status", _in("status", registration)
    )
    _replace_check("file_assets", "file_asset_status", _in("status", asset))
    _replace_check("ingestion_batches", "ingestion_status", _in("status", batch))
    _replace_check(
        "ingestion_batches",
        "completion_timestamp_consistent",
        "(status IN ('pending', 'processing') AND completed_at IS NULL) OR "
        f"(status IN ({closed}) AND completed_at IS NOT NULL)",
    )


def _enum(values: Sequence[str], name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _record_columns() -> tuple[sa.Column[object], ...]:
    return (
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def upgrade() -> None:
    op.alter_column("file_assets", "status", type_=sa.String(11), existing_nullable=False)
    _set_statuses(
        (*_REGISTRATION_STATUSES, "quarantined", "discarded"),
        (*_BATCH_STATUSES, "cancelled"),
        (*_ASSET_STATUSES, "quarantined"),
        "'completed', 'failed', 'cancelled'",
    )

    for table in _INSPECTED_TABLES:
        op.add_column(table, sa.Column("relative_path", sa.String(1024), nullable=True))
        op.add_column(table, sa.Column("detected_format", sa.String(30), nullable=True))
        op.add_column(table, sa.Column("detected_media_type", sa.String(150), nullable=True))
        op.add_column(table, sa.Column("file_category", sa.String(30), nullable=True))
        op.add_column(table, sa.Column("extension_mismatch", sa.Boolean(), nullable=True))
        op.add_column(
            table,
            sa.Column("scan_status", sa.String(11), server_default="not_scanned", nullable=False),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_malware_scan_status"),
            table,
            _in("scan_status", ("not_scanned", "clean", "infected")),
        )
        op.add_column(table, sa.Column("scan_engine", sa.String(150), nullable=True))
        op.add_column(table, sa.Column("scan_signature", sa.String(255), nullable=True))
        op.add_column(table, sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=True))

    op.create_check_constraint(
        op.f("ck_file_registration_operations_infected_never_completed"),
        "file_registration_operations",
        "status <> 'completed' OR scan_status <> 'infected'",
    )
    op.create_check_constraint(
        op.f("ck_file_registration_operations_quarantined_is_infected"),
        "file_registration_operations",
        "status <> 'quarantined' OR scan_status = 'infected'",
    )
    op.create_check_constraint(
        op.f("ck_file_assets_infected_is_quarantined"),
        "file_assets",
        "scan_status <> 'infected' OR status = 'quarantined'",
    )
    op.create_check_constraint(
        op.f("ck_file_assets_deleted_inspection_cleared"),
        "file_assets",
        "status <> 'deleted' OR (relative_path IS NULL AND detected_format IS NULL "
        "AND detected_media_type IS NULL AND file_category IS NULL "
        "AND extension_mismatch IS NULL AND scan_status = 'not_scanned' "
        "AND scan_engine IS NULL AND scan_signature IS NULL AND scanned_at IS NULL)",
    )
    op.create_index(
        "uq_file_registration_operations_batch_relative_path",
        "file_registration_operations",
        ["ingestion_batch_id", "relative_path"],
        unique=True,
        postgresql_where=sa.text("relative_path IS NOT NULL AND status <> 'discarded'"),
    )

    op.add_column("ingestion_batches", sa.Column("name", sa.String(255), nullable=True))
    op.add_column("ingestion_batches", sa.Column("expected_file_count", sa.Integer()))
    op.create_check_constraint(
        op.f("ck_ingestion_batches_expected_file_count_positive"),
        "ingestion_batches",
        "expected_file_count IS NULL OR expected_file_count > 0",
    )

    statuses = (*_REGISTRATION_STATUSES, "quarantined", "discarded")
    op.create_table(
        "registration_events",
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "action",
            _enum(
                (
                    "retry_requested",
                    "rescan_requested",
                    "quarantined",
                    "discarded",
                    "quarantine_expired",
                ),
                "registration_event_action",
            ),
            nullable=False,
        ),
        sa.Column(
            "previous_status", _enum(statuses, "previous_registration_status"), nullable=False
        ),
        sa.Column("new_status", _enum(statuses, "new_registration_status"), nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        *_record_columns(),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_registration_events_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_registration_events")),
    )
    op.create_index(
        op.f("ix_registration_events_actor_user_id"), "registration_events", ["actor_user_id"]
    )
    op.create_index(
        "ix_registration_events_operation_created",
        "registration_events",
        ["operation_id", "created_at"],
    )
    op.create_index(
        "ix_registration_events_project_created",
        "registration_events",
        ["project_id", "created_at"],
    )

    op.create_table(
        "storage_reconciliation_runs",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recognized_objects", sa.Integer(), nullable=False),
        sa.Column("orphans_recorded", sa.Integer(), nullable=False),
        sa.Column("orphans_purged", sa.Integer(), nullable=False),
        sa.Column("cleanup_failures", sa.Integer(), nullable=False),
        sa.Column("missing_objects", sa.Integer(), nullable=False),
        sa.Column("unclassified_paths", sa.Integer(), nullable=False),
        *_record_columns(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_reconciliation_runs")),
    )
    op.create_index(
        "ix_storage_reconciliation_runs_finished_at", "storage_reconciliation_runs", ["finished_at"]
    )
    op.create_table(
        "storage_object_findings",
        sa.Column(
            "kind",
            _enum(("missing_object", "cleanup_failed"), "storage_finding_kind"),
            nullable=False,
        ),
        sa.Column("backend", sa.String(30), nullable=False),
        sa.Column(
            "object_kind", _enum(_OBJECT_KINDS, "storage_finding_object_kind"), nullable=False
        ),
        sa.Column("object_key", sa.String(1024), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("file_asset_id", sa.Uuid(), nullable=True),
        sa.Column("registration_operation_id", sa.Uuid(), nullable=True),
        sa.Column("first_detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        *_record_columns(),
        sa.CheckConstraint(
            "occurrence_count > 0",
            name=op.f("ck_storage_object_findings_occurrence_count_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_object_findings")),
        sa.UniqueConstraint(
            "kind",
            "backend",
            "object_kind",
            "object_key",
            name="uq_storage_object_findings_identity",
        ),
    )
    op.create_index(
        "ix_storage_object_findings_resolved_at", "storage_object_findings", ["resolved_at"]
    )


def downgrade() -> None:
    """Refuse when the earlier release could expose or misread a row; otherwise restore it."""

    unsafe = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM file_registration_operations "
                "WHERE status IN ('quarantined', 'discarded')) "
                "OR EXISTS (SELECT 1 FROM file_assets WHERE status = 'quarantined') "
                "OR EXISTS (SELECT 1 FROM ingestion_batches WHERE status = 'cancelled')"
            )
        )
        .scalar_one()
    )
    if unsafe:
        raise RuntimeError(
            "Quarantined, discarded or cancelled records exist, and the previous release has no "
            "state for them. Purge their projects before downgrading."
        )

    op.drop_table("storage_object_findings")
    op.drop_table("storage_reconciliation_runs")
    op.drop_table("registration_events")

    op.drop_constraint(
        op.f("ck_ingestion_batches_expected_file_count_positive"),
        "ingestion_batches",
        type_="check",
    )
    op.drop_column("ingestion_batches", "expected_file_count")
    op.drop_column("ingestion_batches", "name")

    op.drop_index(
        "uq_file_registration_operations_batch_relative_path",
        table_name="file_registration_operations",
    )
    for table, name in (
        ("file_registration_operations", "infected_never_completed"),
        ("file_registration_operations", "quarantined_is_infected"),
        ("file_assets", "infected_is_quarantined"),
        ("file_assets", "deleted_inspection_cleared"),
        ("file_registration_operations", "malware_scan_status"),
        ("file_assets", "malware_scan_status"),
    ):
        op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    for table in _INSPECTED_TABLES:
        for column in (
            "scanned_at",
            "scan_signature",
            "scan_engine",
            "scan_status",
            "extension_mismatch",
            "file_category",
            "detected_media_type",
            "detected_format",
            "relative_path",
        ):
            op.drop_column(table, column)

    _set_statuses(
        _REGISTRATION_STATUSES, _BATCH_STATUSES, _ASSET_STATUSES, "'completed', 'failed'"
    )
    op.alter_column("file_assets", "status", type_=sa.String(10), existing_nullable=False)
