import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError


def load_storage_intent_migration() -> ModuleType:
    migration_path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "d04e2bc597a1_add_storage_write_intents.py"
    )
    spec = importlib.util.spec_from_file_location("storage_write_intent_migration", migration_path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def configure_online_migration(
    monkeypatch: pytest.MonkeyPatch,
    migration: ModuleType,
    connection: Mock,
) -> None:
    for operation_name in ("create_table", "create_index", "drop_index", "drop_table"):
        monkeypatch.setattr(migration.op, operation_name, Mock())
    monkeypatch.setattr(migration.op, "f", lambda name: name)
    monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
    monkeypatch.setattr(
        migration.context,
        "get_context",
        lambda: SimpleNamespace(as_sql=False),
    )


def test_migration_creates_intent_schema_and_backfills_all_relational_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_storage_intent_migration()
    connection = Mock()
    connection.execute.side_effect = [
        Mock(scalar_one=Mock(return_value=0)),
        Mock(),
        Mock(),
        Mock(),
        Mock(),
    ]
    configure_online_migration(monkeypatch, migration, connection)

    migration.upgrade()

    table_arguments = migration.op.create_table.call_args.args
    assert table_arguments[0] == "storage_write_intents"
    columns = {
        argument.name: argument
        for argument in table_arguments[1:]
        if isinstance(argument, sa.Column)
    }
    assert {
        "backend",
        "object_kind",
        "object_key",
        "file_asset_id",
        "registration_operation_id",
        "transformation_id",
        "is_orphan_cleanup",
        "state",
        "write_started_at",
        "published_at",
        "purge_started_at",
        "purged_at",
        "id",
        "created_at",
        "updated_at",
    } <= columns.keys()
    assert columns["file_asset_id"].nullable
    assert columns["registration_operation_id"].nullable
    assert columns["transformation_id"].nullable
    assert columns["object_kind"].type.enums == [
        "persistent_storage",
        "staging_ready",
        "staging_incoming",
        "storage_temporary",
        "staging_temporary",
    ]
    assert {
        "ck_storage_write_intents_backend_not_blank",
        "ck_storage_write_intents_object_key_not_blank",
        "ck_storage_write_intents_purged_at_state_consistent",
        "ck_storage_write_intents_purged_state_has_timestamp",
        "ck_storage_write_intents_transformation_object_kind_consistent",
        "ck_storage_write_intents_asset_object_kind_consistent",
        "ck_storage_write_intents_registration_object_kind_consistent",
        "ck_storage_write_intents_orphan_cleanup_unassociated",
        "uq_storage_write_intents_physical_identity",
    } <= {argument.name for argument in table_arguments[1:] if isinstance(argument, sa.Constraint)}
    assert {
        ("file_assets.id",),
        ("file_registration_operations.id",),
        ("xlsx_csv_transformations.id",),
    } <= {
        tuple(element.target_fullname for element in argument.elements)
        for argument in table_arguments[1:]
        if isinstance(argument, sa.ForeignKeyConstraint)
    }
    assert {call.args[0] for call in migration.op.create_index.call_args_list} == {
        "ix_storage_write_intents_file_asset_id",
        "ix_storage_write_intents_registration_operation_id",
        "ix_storage_write_intents_transformation_id",
        "ix_storage_write_intents_state_updated_at",
    }

    executed_sql = [str(call.args[0]).lower() for call in connection.execute.call_args_list]
    assert "file_assets" in executed_sql[0]
    assert "file_registration_operations" in executed_sql[0]
    assert "xlsx_csv_transformations" in executed_sql[0]
    backfills = executed_sql[1:]
    assert len(backfills) == 4
    assert "from file_assets as asset" in backfills[0]
    assert "from file_registration_operations as registration" in backfills[1]
    assert "'staging_ready'" in backfills[2]
    assert "from xlsx_csv_transformations as transformation" in backfills[3]
    assert "left join file_assets as output" in backfills[3]
    assert "transformation.id::text" in backfills[3]
    assert all("gen_random_uuid()" in statement for statement in backfills)
    assert all("where " not in statement for statement in backfills)


def test_migration_stops_on_conflicting_relational_object_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_storage_intent_migration()
    connection = Mock()
    connection.execute.return_value.scalar_one.return_value = 1
    configure_online_migration(monkeypatch, migration, connection)

    with pytest.raises(RuntimeError, match="incompatible assets"):
        migration.upgrade()

    assert connection.execute.call_count == 1


@pytest.mark.parametrize("irreversible_count", [1, 2])
def test_downgrade_refuses_irreversible_history(
    monkeypatch: pytest.MonkeyPatch,
    irreversible_count: int,
) -> None:
    migration = load_storage_intent_migration()
    connection = Mock()
    connection.execute.return_value.scalar_one.return_value = irreversible_count
    configure_online_migration(monkeypatch, migration, connection)

    with pytest.raises(RuntimeError, match="Cannot downgrade storage write intents"):
        migration.downgrade()

    downgrade_guard = str(connection.execute.call_args.args[0]).lower()
    assert "status = 'deleted'" in downgrade_guard
    assert "operation_type = 'file_purge'" in downgrade_guard
    assert "status = 'cancelled'" in downgrade_guard
    assert "is_orphan_cleanup" in downgrade_guard
    assert "state in ('writing', 'purge_pending', 'purged')" in downgrade_guard
    assert "'staging_incoming', 'storage_temporary', 'staging_temporary'" in downgrade_guard
    migration.op.drop_table.assert_not_called()


def test_downgrade_allows_only_reconstructable_baseline_intents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_storage_intent_migration()
    connection = Mock()
    connection.execute.return_value.scalar_one.return_value = 0
    configure_online_migration(monkeypatch, migration, connection)

    migration.downgrade()

    migration.op.drop_table.assert_called_once_with("storage_write_intents")
    assert migration.op.drop_index.call_count == 4


def test_offline_downgrade_refuses_without_data_loss_preflight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_storage_intent_migration()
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


def test_offline_upgrade_refuses_before_creating_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_storage_intent_migration()
    get_bind = Mock()
    create_table = Mock()
    monkeypatch.setattr(migration.op, "get_bind", get_bind)
    monkeypatch.setattr(migration.op, "create_table", create_table)
    monkeypatch.setattr(
        migration.context,
        "get_context",
        lambda: SimpleNamespace(as_sql=True),
    )

    with pytest.raises(RuntimeError, match="requires an online relational preflight"):
        migration.upgrade()

    create_table.assert_not_called()
    get_bind.assert_not_called()


def _intent_table_metadata() -> tuple[sa.MetaData, sa.Table]:
    from backend.app.models.storage_write_intent import StorageWriteIntent

    metadata = sa.MetaData()
    for table_name in (
        "file_assets",
        "file_registration_operations",
        "xlsx_csv_transformations",
        "projects",
        "reconstruction_jobs",
    ):
        sa.Table(table_name, metadata, sa.Column("id", sa.Uuid(), primary_key=True))
    intent_table = StorageWriteIntent.__table__.to_metadata(metadata)
    return metadata, intent_table


def test_intent_identity_is_unique_per_backend_namespace_and_key() -> None:
    from backend.app.models.enums import StorageWriteIntentObjectKind

    metadata, table = _intent_table_metadata()
    engine = sa.create_engine("sqlite://")
    metadata.create_all(engine)
    object_key = str(uuid4())
    with engine.begin() as connection:
        connection.execute(
            table.insert().values(
                id=uuid4(),
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=object_key,
            )
        )
        connection.execute(
            table.insert().values(
                id=uuid4(),
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_READY,
                object_key=object_key,
            )
        )
        connection.execute(
            table.insert().values(
                id=uuid4(),
                backend="s3",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=object_key,
            )
        )

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            table.insert().values(
                id=uuid4(),
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=object_key,
            )
        )


@pytest.mark.parametrize(
    "values",
    [
        {
            "object_kind": "storage_temporary",
            "file_asset_id": uuid4(),
        },
        {
            "object_kind": "staging_ready",
            "is_orphan_cleanup": True,
            "registration_operation_id": uuid4(),
        },
        {
            "state": "purged",
        },
    ],
)
def test_intent_integrity_constraints_reject_inconsistent_rows(values: dict[str, object]) -> None:
    from backend.app.models.enums import StorageWriteIntentObjectKind, StorageWriteIntentState

    metadata, table = _intent_table_metadata()
    engine = sa.create_engine("sqlite://")
    metadata.create_all(engine)
    row: dict[str, object] = {
        "id": uuid4(),
        "backend": "local",
        "object_kind": StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        "object_key": str(uuid4()),
        "is_orphan_cleanup": False,
        "state": StorageWriteIntentState.RESERVED,
    }
    row.update(values)

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(table.insert().values(**row))
