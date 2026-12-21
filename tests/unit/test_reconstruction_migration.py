import importlib.util
from pathlib import Path
from types import ModuleType

from backend.app.models.reconstruction import ReconstructionJob
from sqlalchemy import CheckConstraint, ForeignKeyConstraint


def load_reconstruction_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "a82d10f44c6e_add_reconstruction_workflow_records.py"
    )
    spec = importlib.util.spec_from_file_location("reconstruction_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def load_reconstruction_evidence_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "c7f5a1d9e204_add_reconstruction_evidence_lineage.py"
    )
    spec = importlib.util.spec_from_file_location(
        "reconstruction_evidence_migration", migration_path
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_reconstruction_migration_descends_from_m11_and_has_integrity_guards() -> None:
    migration = load_reconstruction_migration()
    assert migration.down_revision == "a9f11c72e6d4"
    constraints = list(ReconstructionJob.__table__.constraints)
    checks = {item.name for item in constraints if isinstance(item, CheckConstraint)}
    foreign_keys = {item.name for item in constraints if isinstance(item, ForeignKeyConstraint)}
    assert "ck_reconstruction_jobs_status_outcome_consistent" in checks
    assert "ck_reconstruction_jobs_outcome_mode_valid" in checks
    assert "ck_reconstruction_jobs_outcome_artifacts_required" in checks
    assert "fk_reconstruction_jobs_analysis_report_same_job" in foreign_keys
    assert "fk_reconstruction_jobs_plan_same_job" in foreign_keys


def test_reconstruction_migration_includes_retry_history_and_downgrade() -> None:
    migration = load_reconstruction_migration()
    assert migration.revision == "a82d10f44c6e"
    contents = Path(migration.__file__).read_text(encoding="utf-8")
    assert '"reconstruction_stage_attempts"' in contents
    assert 'op.drop_table("reconstruction_stage_attempts")' in contents


def test_evidence_lineage_migration_is_single_child_and_trigger_safe() -> None:
    migration = load_reconstruction_evidence_migration()
    contents = Path(migration.__file__).read_text(encoding="utf-8")

    assert migration.revision == "c7f5a1d9e204"
    assert migration.down_revision == "a82d10f44c6e"
    assert "LOCK TABLE analysis_reports IN ACCESS EXCLUSIVE MODE" in contents
    assert "LOCK TABLE reconstruction_plans IN ACCESS EXCLUSIVE MODE" in contents
    assert "DROP TRIGGER IF EXISTS analysis_reports_immutable ON analysis_reports" in contents
    assert (
        "DROP TRIGGER IF EXISTS reconstruction_plans_immutable ON reconstruction_plans" in contents
    )
    assert "CREATE TRIGGER analysis_reports_immutable" in contents
    assert "CREATE TRIGGER reconstruction_plans_immutable" in contents
    assert "Cannot downgrade evidence lineage while enriched report revisions exist" in contents
