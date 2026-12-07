import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


def load_xlsx_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "a11c5c7e902d_add_xlsx_extraction_persistence.py"
    )
    spec = importlib.util.spec_from_file_location("xlsx_migration", migration_path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@pytest.mark.parametrize(
    ("operation_count", "result_count"),
    [(1, 0), (0, 1)],
)
def test_downgrade_refuses_to_drop_xlsx_history_or_results(
    monkeypatch: pytest.MonkeyPatch,
    operation_count: int,
    result_count: int,
) -> None:
    migration = load_xlsx_migration()
    connection = Mock()
    connection.execute.side_effect = [
        Mock(scalar_one=Mock(return_value=operation_count)),
        Mock(scalar_one=Mock(return_value=result_count)),
    ]
    monkeypatch.setattr(
        migration.context,
        "get_context",
        lambda: SimpleNamespace(as_sql=False),
    )
    monkeypatch.setattr(migration.op, "get_bind", lambda: connection)

    with pytest.raises(RuntimeError, match="Cannot downgrade XLSX extraction"):
        migration.downgrade()

    assert connection.execute.call_count == 2


def test_offline_downgrade_is_refused_without_a_data_loss_preflight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_xlsx_migration()
    get_bind = Mock()
    monkeypatch.setattr(
        migration.context,
        "get_context",
        lambda: SimpleNamespace(as_sql=True),
    )
    monkeypatch.setattr(migration.op, "get_bind", get_bind)

    with pytest.raises(RuntimeError, match="requires an online data-loss preflight"):
        migration.downgrade()

    get_bind.assert_not_called()
