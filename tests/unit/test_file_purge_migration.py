import importlib.util
from pathlib import Path
from types import ModuleType
from typing import cast
from unittest.mock import Mock

import pytest
from sqlalchemy import Table


def load_file_purge_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "e512ad80c7f4_add_file_purge_state.py"
    )
    spec = importlib.util.spec_from_file_location("file_purge_migration", migration_path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_file_purge_migration_adds_tombstone_and_cancellation_constraints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_file_purge_migration()
    for operation_name in (
        "drop_constraint",
        "create_check_constraint",
        "alter_column",
        "add_column",
        "execute",
        "create_foreign_key",
        "create_index",
    ):
        monkeypatch.setattr(migration.op, operation_name, Mock())
    monkeypatch.setattr(migration.op, "f", lambda name: name)

    migration.upgrade()

    file_asset_columns = {
        call.args[1].name: call.args[1]
        for call in migration.op.add_column.call_args_list
        if call.args[0] == "file_assets"
    }
    assert {"deleted_at", "deletion_operation_id"} <= file_asset_columns.keys()
    assert "file_purge" in next(
        call.args[2]
        for call in migration.op.create_check_constraint.call_args_list
        if call.args[0] == "processing_operation_type"
    )
    assert "cancelled" in next(
        call.args[2]
        for call in migration.op.create_check_constraint.call_args_list
        if call.args[0] == "processing_operation_status"
    )
    statements = [str(call.args[0]) for call in migration.op.execute.call_args_list]
    assert any("WHERE status = 'deleted'" in statement for statement in statements)
    assert any("deletion_operation_id =" in statement for statement in statements)


def test_file_purge_downgrade_refuses_tombstone_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_file_purge_migration()
    connection = Mock()
    connection.execute.return_value.scalar_one.return_value = True
    monkeypatch.setattr(migration.op, "get_bind", lambda: connection)

    with pytest.raises(RuntimeError, match="Cannot downgrade file-purge schema"):
        migration.downgrade()


def test_tombstone_model_metadata_allows_scrubbed_identity_only_for_deleted_assets() -> None:
    from backend.app.models.file_asset import FileAsset

    table = cast(Table, FileAsset.__table__)
    assert table.c.original_filename.nullable
    assert table.c.sha256.nullable
    assert table.c.storage_backend.nullable
    assert table.c.storage_key.nullable
    assert table.c.deleted_at.nullable
    assert table.c.deletion_operation_id.nullable
    assert any(
        constraint.name == "ck_file_assets_deleted_metadata_consistent"
        for constraint in table.constraints
    )
