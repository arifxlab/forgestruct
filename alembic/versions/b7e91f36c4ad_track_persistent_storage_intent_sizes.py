"""Track byte sizes for persistent storage write intents."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e91f36c4ad"
down_revision: str | None = "f0b64a179c32"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("storage_write_intents", sa.Column("size_bytes", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        "size_bytes_non_negative",
        "storage_write_intents",
        "size_bytes IS NULL OR size_bytes >= 0",
    )
    op.execute(
        """
        UPDATE storage_write_intents AS intent
        SET size_bytes = CASE
            WHEN intent.is_orphan_cleanup AND intent.state <> 'purged' THEN NULL
            WHEN EXISTS (
                SELECT 1 FROM file_assets AS deleted_asset
                WHERE deleted_asset.id = intent.file_asset_id
                  AND deleted_asset.status = 'deleted'
            ) THEN NULL
            ELSE COALESCE(
                (SELECT asset.size_bytes
                 FROM file_assets AS asset
                 WHERE asset.id = intent.file_asset_id),
                (SELECT registration.size_bytes
                 FROM file_registration_operations AS registration
                 WHERE registration.id = intent.registration_operation_id),
                CASE WHEN intent.state IN ('reserved', 'purged') THEN 0 END
            )
        END
        WHERE intent.object_kind = 'persistent_storage'
          AND (intent.file_asset_id IS NOT NULL
               OR intent.registration_operation_id IS NOT NULL
               OR intent.state IN ('reserved', 'purged'))
        """
    )


def downgrade() -> None:
    op.drop_constraint(
        "size_bytes_non_negative",
        "storage_write_intents",
        type_="check",
    )
    op.drop_column("storage_write_intents", "size_bytes")
