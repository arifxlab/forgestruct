"""add durable storage write intents

Revision ID: d04e2bc597a1
Revises: f3c1a8d7e942
Create Date: 2026-12-10 23:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "d04e2bc597a1"
down_revision: str | Sequence[str] | None = "f3c1a8d7e942"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_RELATIONAL_CONFLICTS = sa.text(
    """
    SELECT count(*)
    FROM (
        SELECT 1
        FROM file_assets AS asset
        JOIN file_registration_operations AS registration
          ON registration.storage_backend = asset.storage_backend
         AND registration.storage_key = asset.storage_key
        WHERE asset.registration_operation_id IS DISTINCT FROM registration.id

        UNION ALL

        SELECT 1
        FROM file_assets AS asset
        JOIN file_registration_operations AS registration
          ON registration.id = asset.registration_operation_id
        WHERE registration.storage_backend <> asset.storage_backend
           OR registration.storage_key <> asset.storage_key

        UNION ALL

        SELECT 1
        FROM xlsx_csv_transformations AS transformation
        JOIN file_assets AS source
          ON source.id = transformation.source_file_asset_id
        JOIN file_assets AS output
          ON output.id = transformation.output_file_asset_id
        WHERE output.storage_backend <> source.storage_backend
           OR output.storage_key <> transformation.id::text

        UNION ALL

        SELECT 1
        FROM xlsx_csv_transformations AS transformation
        JOIN file_assets AS source
          ON source.id = transformation.source_file_asset_id
        JOIN file_registration_operations AS registration
          ON registration.storage_backend = source.storage_backend
         AND registration.storage_key = transformation.id::text

        UNION ALL

        SELECT 1
        FROM xlsx_csv_transformations AS transformation
        JOIN file_assets AS source
          ON source.id = transformation.source_file_asset_id
        JOIN file_assets AS asset
          ON asset.storage_backend = source.storage_backend
         AND asset.storage_key = transformation.id::text
        WHERE asset.id IS DISTINCT FROM transformation.output_file_asset_id
    ) AS conflicting_claims
    """
)

_BACKFILL_FILE_ASSETS = sa.text(
    """
    INSERT INTO storage_write_intents (
        id, backend, object_kind, object_key, file_asset_id, state,
        published_at, created_at, updated_at
    )
    SELECT gen_random_uuid(), asset.storage_backend, 'persistent_storage',
           asset.storage_key, asset.id, 'published', asset.updated_at,
           now(), now()
    FROM file_assets AS asset
    ON CONFLICT (backend, object_kind, object_key) DO UPDATE
       SET file_asset_id = COALESCE(
               storage_write_intents.file_asset_id,
               EXCLUDED.file_asset_id
           ),
           state = 'published',
           published_at = COALESCE(
               storage_write_intents.published_at,
               EXCLUDED.published_at
           ),
           updated_at = GREATEST(
               storage_write_intents.updated_at,
               EXCLUDED.updated_at
           )
    """
)

_BACKFILL_REGISTRATION_STORAGE = sa.text(
    """
    INSERT INTO storage_write_intents (
        id, backend, object_kind, object_key, registration_operation_id,
        state, created_at, updated_at
    )
    SELECT gen_random_uuid(), registration.storage_backend,
           'persistent_storage', registration.storage_key, registration.id,
           'reserved', now(), now()
    FROM file_registration_operations AS registration
    ON CONFLICT (backend, object_kind, object_key) DO UPDATE
       SET registration_operation_id = COALESCE(
               storage_write_intents.registration_operation_id,
               EXCLUDED.registration_operation_id
           ),
           updated_at = GREATEST(
               storage_write_intents.updated_at,
               EXCLUDED.updated_at
           )

    """
)

_BACKFILL_REGISTRATION_STAGING = sa.text(
    """
    INSERT INTO storage_write_intents (
        id, backend, object_kind, object_key, registration_operation_id,
        state, created_at, updated_at
    )
    SELECT gen_random_uuid(), 'local', 'staging_ready',
           registration.staging_key, registration.id, 'reserved', now(), now()
    FROM file_registration_operations AS registration
    ON CONFLICT (backend, object_kind, object_key) DO UPDATE
       SET registration_operation_id = COALESCE(
               storage_write_intents.registration_operation_id,
               EXCLUDED.registration_operation_id
           ),
           updated_at = GREATEST(
               storage_write_intents.updated_at,
               EXCLUDED.updated_at
           )
    """
)

_BACKFILL_TRANSFORMATIONS = sa.text(
    """
    INSERT INTO storage_write_intents (
        id, backend, object_kind, object_key, file_asset_id, transformation_id,
        state, published_at, created_at, updated_at
    )
    SELECT gen_random_uuid(), source.storage_backend, 'persistent_storage',
           transformation.id::text, output.id, transformation.id,
           CASE WHEN output.id IS NULL THEN 'reserved' ELSE 'published' END,
           output.updated_at, now(), now()
    FROM xlsx_csv_transformations AS transformation
    JOIN file_assets AS source
      ON source.id = transformation.source_file_asset_id
    LEFT JOIN file_assets AS output
      ON output.id = transformation.output_file_asset_id
    ON CONFLICT (backend, object_kind, object_key) DO UPDATE
       SET file_asset_id = COALESCE(
               storage_write_intents.file_asset_id,
               EXCLUDED.file_asset_id
           ),
           transformation_id = COALESCE(
               storage_write_intents.transformation_id,
               EXCLUDED.transformation_id
           ),
           state = CASE
               WHEN storage_write_intents.state = 'published'
                 OR EXCLUDED.state = 'published'
               THEN 'published'
               ELSE storage_write_intents.state
           END,
           published_at = COALESCE(
               storage_write_intents.published_at,
               EXCLUDED.published_at
           ),
           updated_at = GREATEST(
               storage_write_intents.updated_at,
               EXCLUDED.updated_at
           )
    """
)


def upgrade() -> None:
    """Create stable physical-object intents and backfill relational identities."""

    if context.get_context().as_sql:
        raise RuntimeError("Storage write intent backfill requires an online relational preflight.")

    op.create_table(
        "storage_write_intents",
        sa.Column("backend", sa.String(length=30), nullable=False),
        sa.Column(
            "object_kind",
            sa.Enum(
                "persistent_storage",
                "staging_ready",
                "staging_incoming",
                "storage_temporary",
                "staging_temporary",
                name="storage_write_intent_object_kind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("file_asset_id", sa.Uuid(), nullable=True),
        sa.Column("registration_operation_id", sa.Uuid(), nullable=True),
        sa.Column("transformation_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_orphan_cleanup",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "reserved",
                "writing",
                "published",
                "purge_pending",
                "purged",
                name="storage_write_intent_state",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="reserved",
            nullable=False,
        ),
        sa.Column("write_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purge_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(trim(backend)) > 0",
            name=op.f("ck_storage_write_intents_backend_not_blank"),
        ),
        sa.CheckConstraint(
            "length(trim(object_key)) > 0",
            name=op.f("ck_storage_write_intents_object_key_not_blank"),
        ),
        sa.CheckConstraint(
            "purged_at IS NULL OR state = 'purged'",
            name=op.f("ck_storage_write_intents_purged_at_state_consistent"),
        ),
        sa.CheckConstraint(
            "state <> 'purged' OR purged_at IS NOT NULL",
            name=op.f("ck_storage_write_intents_purged_state_has_timestamp"),
        ),
        sa.CheckConstraint(
            "transformation_id IS NULL OR object_kind = 'persistent_storage'",
            name=op.f("ck_storage_write_intents_transformation_object_kind_consistent"),
        ),
        sa.CheckConstraint(
            "file_asset_id IS NULL OR object_kind IN ('persistent_storage', 'staging_ready')",
            name=op.f("ck_storage_write_intents_asset_object_kind_consistent"),
        ),
        sa.CheckConstraint(
            "registration_operation_id IS NULL OR object_kind IN "
            "('persistent_storage', 'staging_ready', 'staging_incoming')",
            name=op.f("ck_storage_write_intents_registration_object_kind_consistent"),
        ),
        sa.CheckConstraint(
            "is_orphan_cleanup = false OR "
            "(file_asset_id IS NULL AND registration_operation_id IS NULL "
            "AND transformation_id IS NULL)",
            name=op.f("ck_storage_write_intents_orphan_cleanup_unassociated"),
        ),
        sa.ForeignKeyConstraint(
            ["file_asset_id"],
            ["file_assets.id"],
            name=op.f("fk_storage_write_intents_file_asset_id_file_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["registration_operation_id"],
            ["file_registration_operations.id"],
            name=op.f(
                "fk_storage_write_intents_registration_operation_id_file_registration_operations"
            ),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transformation_id"],
            ["xlsx_csv_transformations.id"],
            name=op.f("fk_storage_write_intents_transformation_id_xlsx_csv_transformations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_write_intents")),
        sa.UniqueConstraint(
            "backend",
            "object_kind",
            "object_key",
            name="uq_storage_write_intents_physical_identity",
        ),
    )
    op.create_index(
        "ix_storage_write_intents_file_asset_id",
        "storage_write_intents",
        ["file_asset_id"],
        unique=False,
    )
    op.create_index(
        "ix_storage_write_intents_registration_operation_id",
        "storage_write_intents",
        ["registration_operation_id"],
        unique=False,
    )
    op.create_index(
        "ix_storage_write_intents_transformation_id",
        "storage_write_intents",
        ["transformation_id"],
        unique=False,
    )
    op.create_index(
        "ix_storage_write_intents_state_updated_at",
        "storage_write_intents",
        ["state", "updated_at"],
        unique=False,
    )

    bind = op.get_bind()
    conflict_count = bind.execute(_RELATIONAL_CONFLICTS).scalar_one()
    if conflict_count:
        raise RuntimeError(
            "Cannot backfill storage write intents: existing rows claim the same physical "
            "object for incompatible assets, registrations, or transformations."
        )

    bind.execute(_BACKFILL_FILE_ASSETS)
    bind.execute(_BACKFILL_REGISTRATION_STORAGE)
    bind.execute(_BACKFILL_REGISTRATION_STAGING)
    bind.execute(_BACKFILL_TRANSFORMATIONS)


def downgrade() -> None:
    """Drop only when no tombstone or non-reconstructable intent state exists."""

    if context.get_context().as_sql:
        raise RuntimeError("Storage write intent downgrade requires an online data-loss preflight.")

    bind = op.get_bind()
    irreversible_count = bind.execute(
        sa.text(
            """
            SELECT
                (SELECT count(*) FROM file_assets WHERE status = 'deleted')
              + (SELECT count(*) FROM processing_operations
                  WHERE operation_type = 'file_purge' OR status = 'cancelled')
              + (SELECT count(*) FROM storage_write_intents
                  WHERE is_orphan_cleanup
                     OR state IN ('writing', 'purge_pending', 'purged')
                     OR (state = 'published' AND file_asset_id IS NULL)
                     OR object_kind IN (
                         'staging_incoming', 'storage_temporary', 'staging_temporary'
                     )
                     OR (file_asset_id IS NULL
                         AND registration_operation_id IS NULL
                         AND transformation_id IS NULL))
                AS irreversible_count
            """
        )
    ).scalar_one()
    if irreversible_count:
        raise RuntimeError(
            "Cannot downgrade storage write intents while tombstones, purge/cancelled "
            "history, orphan records, or non-reconstructable intent state exists."
        )

    op.drop_index(
        "ix_storage_write_intents_state_updated_at",
        table_name="storage_write_intents",
    )
    op.drop_index(
        "ix_storage_write_intents_transformation_id",
        table_name="storage_write_intents",
    )
    op.drop_index(
        "ix_storage_write_intents_registration_operation_id",
        table_name="storage_write_intents",
    )
    op.drop_index(
        "ix_storage_write_intents_file_asset_id",
        table_name="storage_write_intents",
    )
    op.drop_table("storage_write_intents")
