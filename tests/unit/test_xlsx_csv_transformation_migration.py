import importlib.util
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest
import sqlalchemy as sa


def load_transformation_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "2a63bdf5e411_add_xlsx_csv_transformations.py"
    )
    spec = importlib.util.spec_from_file_location(
        "xlsx_csv_transformation_migration", migration_path
    )
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def load_project_scoped_idempotency_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "4d91c73a8ef2_scope_xlsx_csv_idempotency_by_project.py"
    )
    spec = importlib.util.spec_from_file_location(
        "xlsx_csv_project_idempotency_migration", migration_path
    )
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_migration_adds_request_table_and_request_scoped_operation_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_transformation_migration()
    for operation_name in (
        "drop_constraint",
        "alter_column",
        "create_check_constraint",
        "add_column",
        "create_unique_constraint",
        "create_table",
        "create_index",
    ):
        monkeypatch.setattr(migration.op, operation_name, Mock())

    def naming_convention(name: str) -> str:
        return name

    monkeypatch.setattr(migration.op, "f", naming_convention)

    migration.upgrade()

    operation_type_check = next(
        call.args[2]
        for call in migration.op.create_check_constraint.call_args_list
        if call.args[0] == "processing_operation_type"
    )
    assert "xlsx_csv_transformation" in operation_type_check
    operation_type_alter = next(
        call.kwargs
        for call in migration.op.alter_column.call_args_list
        if call.args[:2] == ("processing_operations", "operation_type")
    )
    assert operation_type_alter["existing_type"].length == 15
    assert operation_type_alter["type_"].length == 23
    operation_unique = next(
        call.args[2]
        for call in migration.op.create_unique_constraint.call_args_list
        if call.args[0] == "uq_processing_operations_file_asset_type_key"
    )
    assert operation_unique == ["file_asset_id", "operation_type", "operation_key"]

    table_arguments = migration.op.create_table.call_args.args
    assert table_arguments[0] == "xlsx_csv_transformations"
    table_columns = {
        argument.name: argument
        for argument in table_arguments[1:]
        if isinstance(argument, sa.Column)
    }
    assert {
        "source_file_asset_id",
        "worksheet_id",
        "processing_operation_id",
        "idempotency_key",
        "output_file_asset_id",
        "id",
        "created_at",
        "updated_at",
    } <= table_columns.keys()
    idempotency_key_type = table_columns["idempotency_key"].type
    assert isinstance(idempotency_key_type, sa.String)
    assert idempotency_key_type.length == 128
    constraints = [
        argument for argument in table_arguments[1:] if isinstance(argument, sa.Constraint)
    ]
    assert {
        "ck_xlsx_csv_transformations_idempotency_key_not_blank",
        "ck_xlsx_csv_transformations_output_asset_differs_from_source",
        "uq_xlsx_csv_transformations_idempotency_key",
        "uq_xlsx_csv_transformations_processing_operation_id",
        "uq_xlsx_csv_transformations_output_file_asset_id",
    } <= {constraint.name for constraint in constraints}


def test_forward_migration_backfills_project_and_scopes_idempotency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_project_scoped_idempotency_migration()
    for operation_name in (
        "add_column",
        "create_foreign_key",
        "execute",
        "alter_column",
        "drop_constraint",
        "create_unique_constraint",
    ):
        monkeypatch.setattr(migration.op, operation_name, Mock())

    migration.upgrade()

    added_column = migration.op.add_column.call_args.args[1]
    assert added_column.name == "project_id"
    assert added_column.nullable is True

    foreign_key = migration.op.create_foreign_key.call_args
    assert foreign_key.args[:5] == (
        "fk_xlsx_csv_transformations_project_id_projects",
        "xlsx_csv_transformations",
        "projects",
        ["project_id"],
        ["id"],
    )
    assert foreign_key.kwargs["ondelete"] == "RESTRICT"

    backfill = migration.op.execute.call_args.args[0]
    assert "SET project_id = source_asset.project_id" in backfill
    assert "source_asset.id = transformation.source_file_asset_id" in backfill

    altered_column = migration.op.alter_column.call_args
    assert altered_column.args[:2] == ("xlsx_csv_transformations", "project_id")
    assert altered_column.kwargs["nullable"] is False

    dropped_constraint = migration.op.drop_constraint.call_args
    assert dropped_constraint.args[:2] == (
        "uq_xlsx_csv_transformations_idempotency_key",
        "xlsx_csv_transformations",
    )
    assert dropped_constraint.kwargs["type_"] == "unique"
    assert migration.op.create_unique_constraint.call_args.args == (
        "uq_xlsx_csv_transformations_project_idempotency",
        "xlsx_csv_transformations",
        ["project_id", "idempotency_key"],
    )


def test_transformation_model_matches_project_scoped_idempotency_schema() -> None:
    from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation

    table = XlsxCsvTransformation.__table__
    assert table.c.project_id.nullable is False
    assert any(
        foreign_key.target_fullname == "projects.id"
        for foreign_key in table.c.project_id.foreign_keys
    )
    project_idempotency = next(
        constraint
        for constraint in table.constraints
        if constraint.name == "uq_xlsx_csv_transformations_project_idempotency"
    )
    assert [column.name for column in project_idempotency.columns] == [
        "project_id",
        "idempotency_key",
    ]
