"""add tombstone and durable purge operation state

Revision ID: e512ad80c7f4
Revises: d04e2bc597a1
Create Date: 2026-12-11 23:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e512ad80c7f4"
down_revision: str | Sequence[str] | None = "d04e2bc597a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _refuse_irreversible_downgrade() -> None:
    irreversible_state: bool = bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM file_assets WHERE status = 'deleted' "
                "UNION ALL SELECT 1 FROM processing_operations "
                "WHERE operation_type = 'file_purge' OR status = 'cancelled' "
                "UNION ALL SELECT 1 FROM xlsx_csv_transformations "
                "WHERE worksheet_id IS NULL OR idempotency_key IS NULL "
                "UNION ALL SELECT 1 FROM file_registration_operations "
                "WHERE idempotency_key IS NULL OR request_fingerprint IS NULL "
                "OR staging_key IS NULL OR original_filename IS NULL OR sha256 IS NULL "
                "OR storage_backend IS NULL OR storage_key IS NULL)"
            )
        )
        .scalar_one()
    )
    if irreversible_state:
        raise RuntimeError(
            "Cannot downgrade file-purge schema after tombstone or scrubbed purge state exists."
        )


def upgrade() -> None:
    """Add fields and constraints needed for atomic tombstoning and purge history."""

    op.drop_constraint(
        op.f("ck_storage_write_intents_asset_object_kind_consistent"),
        "storage_write_intents",
        type_="check",
    )
    op.create_check_constraint(
        "asset_object_kind_consistent",
        "storage_write_intents",
        "file_asset_id IS NULL OR object_kind IN "
        "('persistent_storage', 'staging_ready', 'staging_incoming')",
    )
    op.execute(
        sa.text(
            "UPDATE storage_write_intents AS intent SET file_asset_id = asset.id "
            "FROM file_assets AS asset "
            "WHERE intent.registration_operation_id = asset.registration_operation_id "
            "AND asset.registration_operation_id IS NOT NULL "
            "AND intent.object_kind IN ('staging_ready', 'staging_incoming') "
            "AND intent.file_asset_id IS NULL"
        )
    )

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction', 'file_purge')",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_status"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_status",
        "processing_operations",
        "status IN ('pending', 'processing', 'retry_wait', 'completed', 'failed', "
        "'needs_attention', 'cancelled')",
    )

    op.drop_constraint(
        op.f("ck_file_assets_original_filename_not_blank"),
        "file_assets",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_file_assets_sha256_length_valid"),
        "file_assets",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_file_assets_storage_key_not_blank"),
        "file_assets",
        type_="check",
    )
    for column in ("original_filename", "sha256", "storage_backend", "storage_key"):
        op.alter_column(
            "file_assets",
            column,
            existing_type=sa.String(),
            nullable=True,
        )
    op.add_column("file_assets", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.add_column("file_assets", sa.Column("deletion_operation_id", sa.Uuid()))

    for column in (
        "idempotency_key",
        "request_fingerprint",
        "staging_key",
        "original_filename",
        "sha256",
        "storage_backend",
        "storage_key",
    ):
        op.drop_constraint(
            op.f(f"ck_file_registration_operations_{_registration_check_name(column)}"),
            "file_registration_operations",
            type_="check",
        )
        op.alter_column(
            "file_registration_operations",
            column,
            existing_type=sa.String(),
            nullable=True,
        )
    for constraint_name, expression in (
        (
            "idempotency_key_not_blank",
            "idempotency_key IS NULL OR length(trim(idempotency_key)) > 0",
        ),
        (
            "request_fingerprint_length_valid",
            "request_fingerprint IS NULL OR length(request_fingerprint) = 64",
        ),
        ("staging_key_not_blank", "staging_key IS NULL OR length(trim(staging_key)) > 0"),
        (
            "original_filename_not_blank",
            "original_filename IS NULL OR length(trim(original_filename)) > 0",
        ),
        ("sha256_length_valid", "sha256 IS NULL OR length(sha256) = 64"),
        (
            "storage_backend_not_blank",
            "storage_backend IS NULL OR length(trim(storage_backend)) > 0",
        ),
        ("storage_key_not_blank", "storage_key IS NULL OR length(trim(storage_key)) > 0"),
    ):
        op.create_check_constraint(
            constraint_name,
            "file_registration_operations",
            expression,
        )

    op.drop_constraint(
        op.f("ck_xlsx_csv_transformations_idempotency_key_not_blank"),
        "xlsx_csv_transformations",
        type_="check",
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "worksheet_id",
        existing_type=sa.Uuid(),
        nullable=True,
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "idempotency_key",
        existing_type=sa.String(length=128),
        nullable=True,
    )
    op.create_check_constraint(
        "idempotency_key_not_blank",
        "xlsx_csv_transformations",
        "idempotency_key IS NULL OR length(trim(idempotency_key)) > 0",
    )

    # Existing DELETED rows predate the durable API. Convert them to resumable
    # tombstones rather than leaving them in an invalid intermediate state.
    op.execute(
        sa.text(
            "INSERT INTO processing_operations ("
            "id, file_asset_id, operation_type, operation_key, status, attempt_count, "
            "lease_generation, created_at, updated_at) "
            "SELECT gen_random_uuid(), id, 'file_purge', 'file-purge-v1', 'pending', 0, 0, "
            "now(), now() FROM file_assets WHERE status = 'deleted' "
            "ON CONFLICT (file_asset_id, operation_type, operation_key) DO NOTHING"
        )
    )
    op.execute(
        sa.text(
            "UPDATE processing_operations SET status = 'cancelled', "
            "lease_generation = lease_generation + CASE WHEN status IN "
            "('pending', 'processing', 'retry_wait') THEN 1 ELSE 0 END, "
            "lease_owner = NULL, lease_expires_at = NULL, next_attempt_at = NULL, "
            "last_error_code = NULL, last_error = NULL, "
            "operation_key = 'deleted-' || id::text, "
            "last_attempt_finished_at = now() "
            "WHERE file_asset_id IN (SELECT id FROM file_assets WHERE status = 'deleted') "
            "AND operation_type <> 'file_purge' "
            "AND status IN ('pending', 'processing', 'retry_wait')"
        )
    )
    op.execute(
        sa.text(
            "UPDATE processing_operations SET lease_owner = NULL, lease_expires_at = NULL, "
            "next_attempt_at = NULL, last_error_code = NULL, last_error = NULL, "
            "operation_key = 'deleted-' || id::text "
            "WHERE file_asset_id IN (SELECT id FROM file_assets WHERE status = 'deleted') "
            "AND operation_type <> 'file_purge'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE file_registration_operations AS registration SET "
            "status = CASE WHEN status IN ('pending', 'processing', 'retry_wait') "
            "THEN 'failed' ELSE status END, "
            "lease_generation = lease_generation + CASE WHEN status IN "
            "('pending', 'processing', 'retry_wait') THEN 1 ELSE 0 END, "
            "lease_owner = NULL, lease_expires_at = NULL, next_attempt_at = NULL, "
            "last_error_code = NULL, last_error = NULL, last_attempt_finished_at = now(), "
            "idempotency_key = NULL, request_fingerprint = NULL, staging_key = NULL, "
            "original_filename = NULL, original_extension = NULL, declared_media_type = NULL, "
            "size_bytes = 0, sha256 = NULL, storage_backend = NULL, storage_key = NULL, "
            "ingestion_batch_id = NULL "
            "WHERE registration.id IN (SELECT registration_operation_id FROM file_assets "
            "WHERE status = 'deleted' AND registration_operation_id IS NOT NULL)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE xlsx_csv_transformations SET worksheet_id = NULL, idempotency_key = NULL "
            "WHERE source_file_asset_id IN (SELECT id FROM file_assets WHERE status = 'deleted') "
            "OR output_file_asset_id IN (SELECT id FROM file_assets WHERE status = 'deleted')"
        )
    )
    op.execute(
        sa.text(
            "UPDATE file_assets AS asset SET "
            "deleted_at = COALESCE(asset.deleted_at, asset.updated_at), "
            "deletion_operation_id = (SELECT operation.id FROM processing_operations AS operation "
            "WHERE operation.file_asset_id = asset.id AND operation.operation_type = 'file_purge' "
            "AND operation.operation_key = 'file-purge-v1'), original_filename = NULL, "
            "original_extension = NULL, declared_media_type = NULL, size_bytes = 0, sha256 = NULL, "
            "storage_backend = NULL, storage_key = NULL, ingestion_batch_id = NULL, "
            "registration_operation_id = NULL "
            "WHERE asset.status = 'deleted'"
        )
    )

    op.create_foreign_key(
        "fk_file_assets_deletion_operation_id_processing_operations",
        "file_assets",
        "processing_operations",
        ["deletion_operation_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_file_assets_deletion_operation_id",
        "file_assets",
        ["deletion_operation_id"],
        unique=False,
    )
    op.create_check_constraint(
        "original_filename_not_blank",
        "file_assets",
        "status = 'deleted' OR length(trim(original_filename)) > 0",
    )
    op.create_check_constraint(
        "sha256_length_valid",
        "file_assets",
        "status = 'deleted' OR length(sha256) = 64",
    )
    op.create_check_constraint(
        "storage_key_not_blank",
        "file_assets",
        "status = 'deleted' OR length(trim(storage_key)) > 0",
    )
    op.create_check_constraint(
        "deleted_metadata_consistent",
        "file_assets",
        "(status = 'deleted' AND deleted_at IS NOT NULL AND deletion_operation_id IS NOT NULL "
        "AND original_filename IS NULL AND original_extension IS NULL "
        "AND declared_media_type IS NULL AND sha256 IS NULL AND storage_backend IS NULL "
        "AND storage_key IS NULL AND size_bytes = 0 AND ingestion_batch_id IS NULL "
        "AND registration_operation_id IS NULL) OR "
        "(status <> 'deleted' AND deleted_at IS NULL AND deletion_operation_id IS NULL "
        "AND original_filename IS NOT NULL AND sha256 IS NOT NULL "
        "AND storage_backend IS NOT NULL AND storage_key IS NOT NULL)",
    )


def _registration_check_name(column: str) -> str:
    return {
        "idempotency_key": "idempotency_key_not_blank",
        "request_fingerprint": "request_fingerprint_length_valid",
        "staging_key": "staging_key_not_blank",
        "original_filename": "original_filename_not_blank",
        "sha256": "sha256_length_valid",
        "storage_backend": "storage_backend_not_blank",
        "storage_key": "storage_key_not_blank",
    }[column]


def downgrade() -> None:
    """Refuse to reverse destructive state; otherwise restore prior constraints."""

    _refuse_irreversible_downgrade()

    op.execute(
        sa.text(
            "UPDATE storage_write_intents SET file_asset_id = NULL "
            "WHERE object_kind = 'staging_incoming'"
        )
    )
    op.drop_constraint(
        op.f("ck_storage_write_intents_asset_object_kind_consistent"),
        "storage_write_intents",
        type_="check",
    )
    op.create_check_constraint(
        "asset_object_kind_consistent",
        "storage_write_intents",
        "file_asset_id IS NULL OR object_kind IN ('persistent_storage', 'staging_ready')",
    )

    op.drop_constraint(
        op.f("ck_file_assets_deleted_metadata_consistent"),
        "file_assets",
        type_="check",
    )
    for name in (
        "original_filename_not_blank",
        "sha256_length_valid",
        "storage_key_not_blank",
    ):
        op.drop_constraint(op.f(f"ck_file_assets_{name}"), "file_assets", type_="check")
    op.drop_index("ix_file_assets_deletion_operation_id", table_name="file_assets")
    op.drop_constraint(
        "fk_file_assets_deletion_operation_id_processing_operations",
        "file_assets",
        type_="foreignkey",
    )
    op.drop_column("file_assets", "deletion_operation_id")
    op.drop_column("file_assets", "deleted_at")
    for column, column_type in (
        ("original_filename", sa.String(length=255)),
        ("sha256", sa.String(length=64)),
        ("storage_backend", sa.String(length=30)),
        ("storage_key", sa.String(length=1024)),
    ):
        op.alter_column(
            "file_assets",
            column,
            existing_type=column_type,
            nullable=False,
        )
    op.create_check_constraint(
        "original_filename_not_blank",
        "file_assets",
        "length(trim(original_filename)) > 0",
    )
    op.create_check_constraint("sha256_length_valid", "file_assets", "length(sha256) = 64")
    op.create_check_constraint(
        "storage_key_not_blank",
        "file_assets",
        "length(trim(storage_key)) > 0",
    )

    op.drop_constraint(
        op.f("ck_xlsx_csv_transformations_idempotency_key_not_blank"),
        "xlsx_csv_transformations",
        type_="check",
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "idempotency_key",
        existing_type=sa.String(length=128),
        nullable=False,
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "worksheet_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.create_check_constraint(
        "idempotency_key_not_blank",
        "xlsx_csv_transformations",
        "length(trim(idempotency_key)) > 0",
    )

    for column, check_name, expression in (
        ("idempotency_key", "idempotency_key_not_blank", "length(trim(idempotency_key)) > 0"),
        (
            "request_fingerprint",
            "request_fingerprint_length_valid",
            "length(request_fingerprint) = 64",
        ),
        ("staging_key", "staging_key_not_blank", "length(trim(staging_key)) > 0"),
        ("original_filename", "original_filename_not_blank", "length(trim(original_filename)) > 0"),
        ("sha256", "sha256_length_valid", "length(sha256) = 64"),
        ("storage_backend", "storage_backend_not_blank", "length(trim(storage_backend)) > 0"),
        ("storage_key", "storage_key_not_blank", "length(trim(storage_key)) > 0"),
    ):
        op.drop_constraint(
            op.f(f"ck_file_registration_operations_{check_name}"),
            "file_registration_operations",
            type_="check",
        )
        op.alter_column(
            "file_registration_operations",
            column,
            existing_type=sa.String(),
            nullable=False,
        )
        op.create_check_constraint(
            check_name,
            "file_registration_operations",
            expression,
        )

    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_status"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_status",
        "processing_operations",
        "status IN ('pending', 'processing', 'retry_wait', 'completed', 'failed', "
        "'needs_attention')",
    )
    op.drop_constraint(
        op.f("ck_processing_operations_processing_operation_type"),
        "processing_operations",
        type_="check",
    )
    op.create_check_constraint(
        "processing_operation_type",
        "processing_operations",
        "operation_type IN ('pdf_extraction', 'docx_extraction', 'xlsx_extraction', "
        "'xlsx_csv_transformation', 'csv_extraction')",
    )
