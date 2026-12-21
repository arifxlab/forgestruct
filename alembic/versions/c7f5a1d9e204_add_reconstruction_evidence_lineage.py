"""add reconstruction evidence lineage and versioned hashes

Revision ID: c7f5a1d9e204
Revises: a82d10f44c6e
Create Date: 2026-12-17 00:00:00.000000

"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "c7f5a1d9e204"
down_revision: str | Sequence[str] | None = "a82d10f44c6e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEGACY_PAYLOAD_SCHEMA_VERSION = 1
_CANONICALIZATION_VERSION = 1


def _content_sha256(payload: Any, *, payload_schema_version: int) -> str:
    if not isinstance(payload, dict):
        raise RuntimeError("Reconstruction evidence payload must be a JSON object for backfill.")
    envelope = {
        "payload_schema_version": payload_schema_version,
        "canonicalization_version": _CANONICALIZATION_VERSION,
        "payload": payload,
    }
    try:
        canonical = json.dumps(
            envelope,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeEncodeError) as error:
        raise RuntimeError(
            "Reconstruction evidence payload cannot be canonically hashed."
        ) from error
    return hashlib.sha256(canonical).hexdigest()


def _backfill_evidence_metadata(connection: sa.Connection) -> None:
    reports = connection.execute(
        sa.text(
            "SELECT id, reconstruction_job_id, revision, source_manifest_sha256, payload "
            "FROM analysis_reports ORDER BY reconstruction_job_id, revision, id"
        )
    ).mappings()
    report_hashes: dict[tuple[Any, Any], tuple[int, str, str]] = {}
    for row in reports:
        if row["revision"] != 1:
            raise RuntimeError(
                "Legacy report revisions above 1 lack M12.4 parent lineage; migration aborted."
            )
        job_manifest = connection.scalar(
            sa.text("SELECT manifest_sha256 FROM reconstruction_jobs WHERE id = :job_id"),
            {"job_id": row["reconstruction_job_id"]},
        )
        if job_manifest != row["source_manifest_sha256"]:
            raise RuntimeError("Legacy report manifest does not match its job; migration aborted.")
        content_sha256 = _content_sha256(
            row["payload"], payload_schema_version=_LEGACY_PAYLOAD_SCHEMA_VERSION
        )
        connection.execute(
            sa.text(
                "UPDATE analysis_reports SET content_sha256 = :content_sha256, "
                "payload_schema_version = :schema_version, "
                "canonicalization_version = :canonicalization_version WHERE id = :id"
            ),
            {
                "id": row["id"],
                "content_sha256": content_sha256,
                "schema_version": _LEGACY_PAYLOAD_SCHEMA_VERSION,
                "canonicalization_version": _CANONICALIZATION_VERSION,
            },
        )
        report_hashes[(row["reconstruction_job_id"], row["id"])] = (
            row["revision"],
            content_sha256,
            row["source_manifest_sha256"],
        )

    plans = connection.execute(
        sa.text(
            "SELECT p.id, p.reconstruction_job_id, p.analysis_report_id, "
            "p.source_manifest_sha256, p.payload, j.manifest_sha256, j.strategy "
            "FROM reconstruction_plans AS p "
            "JOIN reconstruction_jobs AS j ON j.id = p.reconstruction_job_id "
            "ORDER BY p.reconstruction_job_id, p.revision, p.id"
        )
    ).mappings()
    for row in plans:
        report_metadata = report_hashes.get(
            (row["reconstruction_job_id"], row["analysis_report_id"])
        )
        if report_metadata is None:
            raise RuntimeError(
                "Legacy plan report relationship is inconsistent; migration aborted."
            )
        report_revision, report_sha256, report_manifest_sha256 = report_metadata
        if (
            row["source_manifest_sha256"] != row["manifest_sha256"]
            or report_manifest_sha256 != row["manifest_sha256"]
            or row["strategy"] not in {"faithful", "modernization"}
        ):
            raise RuntimeError("Legacy plan lineage is inconsistent; migration aborted.")
        content_sha256 = _content_sha256(
            row["payload"], payload_schema_version=_LEGACY_PAYLOAD_SCHEMA_VERSION
        )
        connection.execute(
            sa.text(
                "UPDATE reconstruction_plans SET analysis_report_revision = :report_revision, "
                "analysis_report_sha256 = :report_sha256, content_sha256 = :content_sha256, "
                "payload_schema_version = :schema_version, "
                "canonicalization_version = :canonicalization_version, strategy = :strategy "
                "WHERE id = :id"
            ),
            {
                "id": row["id"],
                "report_revision": report_revision,
                "report_sha256": report_sha256,
                "content_sha256": content_sha256,
                "schema_version": _LEGACY_PAYLOAD_SCHEMA_VERSION,
                "canonicalization_version": _CANONICALIZATION_VERSION,
                "strategy": row["strategy"],
            },
        )


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        raise RuntimeError(
            "Reconstruction evidence migration requires transactional PostgreSQL DDL."
        )

    connection.exec_driver_sql("LOCK TABLE analysis_reports IN ACCESS EXCLUSIVE MODE")
    connection.exec_driver_sql("LOCK TABLE reconstruction_plans IN ACCESS EXCLUSIVE MODE")

    op.add_column("analysis_reports", sa.Column("content_sha256", sa.String(64), nullable=True))
    op.add_column(
        "analysis_reports", sa.Column("payload_schema_version", sa.Integer(), nullable=True)
    )
    op.add_column(
        "analysis_reports", sa.Column("canonicalization_version", sa.Integer(), nullable=True)
    )
    op.add_column("analysis_reports", sa.Column("parent_report_id", sa.Uuid(), nullable=True))
    op.add_column(
        "analysis_reports", sa.Column("parent_report_revision", sa.Integer(), nullable=True)
    )
    op.add_column(
        "analysis_reports", sa.Column("parent_report_sha256", sa.String(64), nullable=True)
    )

    op.add_column("reconstruction_plans", sa.Column("analysis_report_revision", sa.Integer()))
    op.add_column("reconstruction_plans", sa.Column("analysis_report_sha256", sa.String(64)))
    op.add_column("reconstruction_plans", sa.Column("content_sha256", sa.String(64)))
    op.add_column("reconstruction_plans", sa.Column("payload_schema_version", sa.Integer()))
    op.add_column("reconstruction_plans", sa.Column("canonicalization_version", sa.Integer()))
    op.add_column("reconstruction_plans", sa.Column("strategy", sa.String(32)))

    op.execute("DROP TRIGGER IF EXISTS analysis_reports_immutable ON analysis_reports")
    op.execute("DROP TRIGGER IF EXISTS reconstruction_plans_immutable ON reconstruction_plans")
    _backfill_evidence_metadata(connection)

    op.alter_column(
        "analysis_reports", "content_sha256", existing_type=sa.String(64), nullable=False
    )
    op.alter_column(
        "analysis_reports", "payload_schema_version", existing_type=sa.Integer(), nullable=False
    )
    op.alter_column(
        "analysis_reports", "canonicalization_version", existing_type=sa.Integer(), nullable=False
    )
    for column, column_type in (
        ("analysis_report_revision", sa.Integer()),
        ("analysis_report_sha256", sa.String(64)),
        ("content_sha256", sa.String(64)),
        ("payload_schema_version", sa.Integer()),
        ("canonicalization_version", sa.Integer()),
        ("strategy", sa.String(32)),
    ):
        op.alter_column("reconstruction_plans", column, existing_type=column_type, nullable=False)

    op.create_unique_constraint(
        "report_lineage_target_unique",
        "analysis_reports",
        ["reconstruction_job_id", "id", "revision", "content_sha256"],
    )
    op.create_foreign_key(
        "fk_analysis_reports_parent_lineage",
        "analysis_reports",
        "analysis_reports",
        [
            "reconstruction_job_id",
            "parent_report_id",
            "parent_report_revision",
            "parent_report_sha256",
        ],
        ["reconstruction_job_id", "id", "revision", "content_sha256"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "fk_reconstruction_plans_job_analysis_report", "reconstruction_plans", type_="foreignkey"
    )
    op.create_foreign_key(
        "fk_reconstruction_plans_job_analysis_report",
        "reconstruction_plans",
        "analysis_reports",
        [
            "reconstruction_job_id",
            "analysis_report_id",
            "analysis_report_revision",
            "analysis_report_sha256",
        ],
        ["reconstruction_job_id", "id", "revision", "content_sha256"],
        ondelete="RESTRICT",
    )
    for table, constraint, expression in (
        (
            "analysis_reports",
            "content_sha256_length_valid",
            "length(content_sha256) = 64",
        ),
        (
            "analysis_reports",
            "payload_schema_version_positive",
            "payload_schema_version > 0",
        ),
        (
            "analysis_reports",
            "canonicalization_version_positive",
            "canonicalization_version > 0",
        ),
        (
            "analysis_reports",
            "parent_report_sha256_length_valid",
            "parent_report_sha256 IS NULL OR length(parent_report_sha256) = 64",
        ),
        (
            "analysis_reports",
            "parent_lineage_consistent",
            "((revision = 1 AND parent_report_id IS NULL AND parent_report_revision IS NULL "
            "AND parent_report_sha256 IS NULL) OR (revision > 1 AND parent_report_id IS NOT NULL "
            "AND parent_report_revision IS NOT NULL AND parent_report_revision = 1 "
            "AND parent_report_sha256 IS NOT NULL))",
        ),
        (
            "reconstruction_plans",
            "analysis_report_sha256_length_valid",
            "length(analysis_report_sha256) = 64",
        ),
        (
            "reconstruction_plans",
            "content_sha256_length_valid",
            "length(content_sha256) = 64",
        ),
        (
            "reconstruction_plans",
            "payload_schema_version_positive",
            "payload_schema_version > 0",
        ),
        (
            "reconstruction_plans",
            "canonicalization_version_positive",
            "canonicalization_version > 0",
        ),
        (
            "reconstruction_plans",
            "reconstruction_plan_strategy",
            "strategy IN ('faithful', 'modernization')",
        ),
    ):
        op.create_check_constraint(constraint, table, expression)

    op.execute(
        "CREATE TRIGGER analysis_reports_immutable BEFORE UPDATE OR DELETE ON analysis_reports "
        "FOR EACH ROW EXECUTE FUNCTION prevent_reconstruction_evidence_mutation()"
    )
    op.execute(
        "CREATE TRIGGER reconstruction_plans_immutable BEFORE UPDATE OR DELETE "
        "ON reconstruction_plans FOR EACH ROW "
        "EXECUTE FUNCTION prevent_reconstruction_evidence_mutation()"
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        raise RuntimeError(
            "Reconstruction evidence migration requires transactional PostgreSQL DDL."
        )
    connection.exec_driver_sql("LOCK TABLE analysis_reports IN ACCESS EXCLUSIVE MODE")
    connection.exec_driver_sql("LOCK TABLE reconstruction_plans IN ACCESS EXCLUSIVE MODE")
    enriched_reports = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM analysis_reports WHERE revision > 1)")
    )
    if enriched_reports:
        raise RuntimeError(
            "Cannot downgrade evidence lineage while enriched report revisions exist."
        )

    op.drop_constraint(
        "fk_reconstruction_plans_job_analysis_report", "reconstruction_plans", type_="foreignkey"
    )
    op.create_foreign_key(
        "fk_reconstruction_plans_job_analysis_report",
        "reconstruction_plans",
        "analysis_reports",
        ["reconstruction_job_id", "analysis_report_id"],
        ["reconstruction_job_id", "id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("fk_analysis_reports_parent_lineage", "analysis_reports", type_="foreignkey")
    for table, constraint in (
        ("analysis_reports", "content_sha256_length_valid"),
        ("analysis_reports", "payload_schema_version_positive"),
        ("analysis_reports", "canonicalization_version_positive"),
        ("analysis_reports", "parent_report_sha256_length_valid"),
        ("analysis_reports", "parent_lineage_consistent"),
        ("reconstruction_plans", "analysis_report_sha256_length_valid"),
        ("reconstruction_plans", "content_sha256_length_valid"),
        ("reconstruction_plans", "payload_schema_version_positive"),
        (
            "reconstruction_plans",
            "canonicalization_version_positive",
        ),
        (
            "reconstruction_plans",
            "reconstruction_plan_strategy",
        ),
    ):
        op.drop_constraint(constraint, table, type_="check")
    op.drop_constraint("report_lineage_target_unique", "analysis_reports", type_="unique")

    for column in (
        "strategy",
        "canonicalization_version",
        "payload_schema_version",
        "content_sha256",
        "analysis_report_sha256",
        "analysis_report_revision",
    ):
        op.drop_column("reconstruction_plans", column)
    for column in (
        "parent_report_sha256",
        "parent_report_revision",
        "parent_report_id",
        "canonicalization_version",
        "payload_schema_version",
        "content_sha256",
    ):
        op.drop_column("analysis_reports", column)
