from __future__ import annotations

import importlib.util
from io import StringIO
from pathlib import Path
from types import ModuleType

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql


def load_modernization_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "d7b1c9a4f263_add_modernization_analysis.py"
    )
    spec = importlib.util.spec_from_file_location("modernization_migration_unit", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_modernization_migration_compiles_postgresql_ddl() -> None:
    output = StringIO()
    context = MigrationContext.configure(
        dialect=postgresql.dialect(),
        opts={"as_sql": True, "output_buffer": output},
    )
    migration = load_modernization_migration()

    with Operations.context(context):
        migration.upgrade()

    sql = output.getvalue()
    assert "CREATE TABLE modernization_runs" in sql
    assert "CREATE TABLE modernization_plans" in sql
    assert "fk_modernization_run_exact_input_revision" in sql
    assert "fk_processing_operations_modernization_owner" in sql
    assert "modernization_plan_lineage_target_unique" in sql
    assert "modernization_analysis" in sql
