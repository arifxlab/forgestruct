"""backfill size and publication of ready staging intents created for old registrations

Revision ID: c4e8a7d15b92
Revises: b7e91f36c4ad
Create Date: 2026-12-28 02:30:00.000000

Revision d04e2bc597a1 recorded the staged copy of every existing registration as `reserved`, even
for registrations that had already completed, and no later revision recorded its size.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8a7d15b92"
down_revision: str | Sequence[str] | None = "b7e91f36c4ad"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Admission measured the staged file before it stored the registration, so the registered size is
# the staged size. Registrations scrubbed by a file deletion have no staging key and stay unknown.
_BACKFILL_READY_STAGING_SIZES = sa.text(
    """
    UPDATE storage_write_intents AS intent
    SET size_bytes = registration.size_bytes
    FROM file_registration_operations AS registration
    WHERE registration.id = intent.registration_operation_id
      AND registration.staging_key = intent.object_key
      AND intent.backend = 'local'
      AND intent.object_kind = 'staging_ready'
      AND intent.state <> 'purged'
      AND intent.size_bytes IS NULL
    """
)

# Admission also required a published staged file, so publication happened no later than the
# registration was created. Only committed completions with a live asset qualify; every other
# registration keeps its state and therefore its content.
_PUBLISH_COMPLETED_READY_STAGING = sa.text(
    """
    UPDATE storage_write_intents AS intent
    SET state = 'published',
        published_at = COALESCE(intent.published_at, registration.created_at)
    FROM file_registration_operations AS registration
    JOIN file_assets AS asset
      ON asset.registration_operation_id = registration.id
    WHERE registration.id = intent.registration_operation_id
      AND registration.staging_key = intent.object_key
      AND registration.status = 'completed'
      AND asset.status <> 'deleted'
      AND intent.backend = 'local'
      AND intent.object_kind = 'staging_ready'
      AND intent.state = 'reserved'
    """
)


def upgrade() -> None:
    op.execute(_BACKFILL_READY_STAGING_SIZES)
    op.execute(_PUBLISH_COMPLETED_READY_STAGING)


def downgrade() -> None:
    """Keep the corrected values: they are true and valid under the previous schema."""
