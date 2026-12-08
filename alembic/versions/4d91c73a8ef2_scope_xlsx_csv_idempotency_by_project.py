"""scope XLSX CSV idempotency to source project

Revision ID: 4d91c73a8ef2
Revises: 2a63bdf5e411
Create Date: 2026-12-08 14:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4d91c73a8ef2"
down_revision: str | Sequence[str] | None = "2a63bdf5e411"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Backfill source project provenance and scope transformation idempotency."""

    op.add_column(
        "xlsx_csv_transformations",
        sa.Column("project_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_xlsx_csv_transformations_project_id_projects",
        "xlsx_csv_transformations",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        "UPDATE xlsx_csv_transformations AS transformation "
        "SET project_id = source_asset.project_id "
        "FROM file_assets AS source_asset "
        "WHERE source_asset.id = transformation.source_file_asset_id"
    )
    op.alter_column(
        "xlsx_csv_transformations",
        "project_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.drop_constraint(
        "uq_xlsx_csv_transformations_idempotency_key",
        "xlsx_csv_transformations",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_xlsx_csv_transformations_project_idempotency",
        "xlsx_csv_transformations",
        ["project_id", "idempotency_key"],
    )


def downgrade() -> None:
    """Restore global idempotency uniqueness when the data permits it."""

    duplicate_keys_exist = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM xlsx_csv_transformations "
                "GROUP BY idempotency_key HAVING count(*) > 1"
                ")"
            )
        )
        .scalar_one()
    )
    if duplicate_keys_exist:
        raise RuntimeError(
            "Cannot downgrade project-scoped idempotency while duplicate keys exist."
        )

    op.drop_constraint(
        "uq_xlsx_csv_transformations_project_idempotency",
        "xlsx_csv_transformations",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_xlsx_csv_transformations_idempotency_key",
        "xlsx_csv_transformations",
        ["idempotency_key"],
    )
    op.drop_constraint(
        "fk_xlsx_csv_transformations_project_id_projects",
        "xlsx_csv_transformations",
        type_="foreignkey",
    )
    op.drop_column("xlsx_csv_transformations", "project_id")
