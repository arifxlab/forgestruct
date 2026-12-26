import io
import json
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from scripts import database_backup


def _write_tar(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, mode="w:gz") as archive:
        for name, payload in members.items():
            member = tarfile.TarInfo(name)
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))


def _prepare_backup_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(database_backup, "_assert_writer_services_stopped", Mock())
    monkeypatch.setattr(database_backup, "_assert_storage_inventory_consistent", Mock())
    monkeypatch.setattr(database_backup, "verify_backup", Mock())

    def create_database_backup(path: Path) -> None:
        path.write_bytes(b"custom-format-database")

    def create_volume_archive(path: Path, volume_path: str) -> None:
        if volume_path == database_backup.VOLUME_PATHS["storage"]:
            _write_tar(path, {"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa": b"persistent"})
        else:
            _write_tar(path, {"ready/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb": b"staged"})

    monkeypatch.setattr(database_backup, "create_backup", create_database_backup)
    monkeypatch.setattr(database_backup, "_archive_volume", create_volume_archive)


def _make_retention_candidate(root: Path, name: str) -> Path:
    candidate = root / name
    candidate.mkdir()
    for artifact in (
        database_backup.DATABASE_BACKUP_NAME,
        database_backup.STORAGE_ARCHIVE_NAME,
        database_backup.STAGING_ARCHIVE_NAME,
    ):
        (candidate / artifact).write_bytes(b"stub")
    (candidate / database_backup.BACKUP_MANIFEST_NAME).write_text("{}", encoding="utf-8")
    return candidate


def test_restore_requires_an_explicitly_named_disposable_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify_backup = Mock()
    monkeypatch.setattr(database_backup, "verify_backup", verify_backup)
    backup_path = tmp_path / "backup.dump"

    with pytest.raises(ValueError, match="new database named"):
        database_backup.restore_backup(backup_path, "forgestruct")

    verify_backup.assert_not_called()


def test_backup_does_not_overwrite_or_remove_an_existing_file(tmp_path: Path) -> None:
    backup_path = tmp_path / "existing.dump"
    backup_path.write_bytes(b"operator backup")

    with pytest.raises(FileExistsError):
        database_backup.create_backup(backup_path)

    assert backup_path.read_bytes() == b"operator backup"


def test_compose_uses_the_configured_environment_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FORGESTRUCT_ENV_FILE", "../../.env.example")

    command = database_backup._compose("ps")

    assert command[:4] == [
        "docker",
        "compose",
        "--env-file",
        str((database_backup.COMPOSE_FILE.parent / "../../.env.example").resolve()),
    ]


def test_backup_guard_includes_maintenance_profile_and_rejects_running_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compose_output = json.dumps([{"Service": "storage-reconciliation", "State": "running"}]).encode(
        "utf-8"
    )
    run_for_output = Mock(return_value=compose_output)
    monkeypatch.setattr(database_backup, "_run_for_output", run_for_output)

    with pytest.raises(RuntimeError, match="storage maintenance services to be stopped"):
        database_backup._assert_writer_services_stopped()

    command = run_for_output.call_args.args[0]
    configured_profiles = [
        command[index + 1] for index, argument in enumerate(command[:-1]) if argument == "--profile"
    ]
    assert configured_profiles == ["ops", "maintenance"]


def test_backup_set_verifies_database_storage_and_staging_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    backup_set = tmp_path / "coordinated-backup"

    database_backup.create_backup_set(backup_set)
    manifest = database_backup.verify_backup_set(backup_set)
    disk_manifest = json.loads(
        (backup_set / database_backup.BACKUP_MANIFEST_NAME).read_text(encoding="utf-8")
    )

    assert manifest["consistency_protocol"] == "application_writers_stopped"
    assert disk_manifest["format_version"] == database_backup.BACKUP_SET_FORMAT_VERSION
    assert (backup_set / database_backup.DATABASE_BACKUP_NAME).read_bytes() == (
        b"custom-format-database"
    )
    assert (backup_set / database_backup.STORAGE_ARCHIVE_NAME).is_file()
    assert (backup_set / database_backup.STAGING_ARCHIVE_NAME).is_file()


def test_backup_set_refuses_running_application_writers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        database_backup,
        "_run_for_output",
        lambda command: b'[{"Service":"processing-worker","State":"running"}]',
    )

    with pytest.raises(RuntimeError, match="services to be stopped"):
        database_backup.create_backup_set(tmp_path / "unsafe-backup")

    assert list(tmp_path.iterdir()) == []


def test_backup_set_discards_partial_snapshot_if_writers_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    writer_checks = Mock(side_effect=[None, RuntimeError("writer restarted")])
    monkeypatch.setattr(database_backup, "_assert_writer_services_stopped", writer_checks)

    with pytest.raises(RuntimeError, match="writer restarted"):
        database_backup.create_backup_set(tmp_path / "interrupted-backup")

    assert writer_checks.call_count == 2
    assert list(tmp_path.iterdir()) == []


def test_backup_set_refuses_storage_inventory_errors_before_dumping_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    inventory_check = Mock(side_effect=RuntimeError("storage inventory is inconsistent"))
    database_dump = Mock()
    monkeypatch.setattr(database_backup, "_assert_storage_inventory_consistent", inventory_check)
    monkeypatch.setattr(database_backup, "create_backup", database_dump)

    with pytest.raises(RuntimeError, match="storage inventory is inconsistent"):
        database_backup.create_backup_set(tmp_path / "inconsistent-backup")

    database_dump.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_backup_set_refuses_non_local_storage_before_inventory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compose_run = Mock(side_effect=RuntimeError("local-volume backup is unsupported"))
    monkeypatch.setattr(database_backup, "_run", compose_run)

    with pytest.raises(RuntimeError, match="local-volume backup is unsupported"):
        database_backup._assert_storage_inventory_consistent()

    command = compose_run.call_args.args[0]
    assert "storage_backend" in " ".join(command)


def test_backup_set_refuses_unknown_compose_writer_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        database_backup,
        "_run_for_output",
        lambda command: b'[{"Service":"api","State":"unknown"}]',
    )

    with pytest.raises(RuntimeError, match="services to be stopped"):
        database_backup._assert_writer_services_stopped()


def test_backup_set_refuses_existing_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    backup_set = tmp_path / "existing-backup"
    backup_set.mkdir()
    marker = backup_set / "operator-data"
    marker.write_bytes(b"preserve")

    with pytest.raises(FileExistsError):
        database_backup.create_backup_set(backup_set)

    assert marker.read_bytes() == b"preserve"


def test_backup_set_rejects_path_traversal_in_archives(tmp_path: Path) -> None:
    archive_path = tmp_path / "unsafe.tar.gz"
    _write_tar(archive_path, {"../outside": b"not safe"})

    with pytest.raises(ValueError, match="unsafe path"):
        database_backup._verify_volume_archive(archive_path)


def test_restore_backup_set_round_trips_both_file_volumes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    backup_set = tmp_path / "coordinated-backup"
    database_backup.create_backup_set(backup_set)
    restored_databases: list[str] = []
    monkeypatch.setattr(
        database_backup,
        "restore_backup",
        lambda path, target: restored_databases.append(target),
    )
    restore_directory = tmp_path / "restore-target"

    database_backup.restore_backup_set(
        backup_set,
        "forgestruct_restore_backup_drill",
        restore_directory,
    )

    assert restored_databases == ["forgestruct_restore_backup_drill"]
    assert (
        restore_directory / "storage" / "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    ).read_bytes() == b"persistent"
    assert (
        restore_directory / "staging" / "ready" / "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    ).read_bytes() == b"staged"


def test_restore_backup_set_refuses_existing_directory_without_touching_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    backup_set = tmp_path / "coordinated-backup"
    database_backup.create_backup_set(backup_set)
    restore_database = Mock()
    monkeypatch.setattr(database_backup, "restore_backup", restore_database)
    restore_directory = tmp_path / "operator-directory"
    restore_directory.mkdir()
    marker = restore_directory / "operator-data"
    marker.write_bytes(b"preserve")

    with pytest.raises(FileExistsError):
        database_backup.restore_backup_set(
            backup_set,
            "forgestruct_restore_backup_drill",
            restore_directory,
        )

    assert marker.read_bytes() == b"preserve"
    restore_database.assert_not_called()


def test_backup_set_detects_artifact_corruption(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _prepare_backup_set(monkeypatch)
    backup_set = tmp_path / "coordinated-backup"
    database_backup.create_backup_set(backup_set)
    with (backup_set / database_backup.STORAGE_ARCHIVE_NAME).open("ab") as archive:
        archive.write(b"corrupt")

    with pytest.raises(ValueError, match="size does not match"):
        database_backup.verify_backup_set(backup_set)


def test_backup_retention_dry_run_preserves_minimum_and_deletes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "off-host-backups"
    root.mkdir()
    created_at = {
        "newest": datetime(2025, 12, 22, tzinfo=UTC),
        "expired-newer": datetime(2025, 9, 23, tzinfo=UTC),
        "expired-older": datetime(2025, 6, 25, tzinfo=UTC),
        "expired-oldest": datetime(2025, 3, 27, tzinfo=UTC),
    }
    for name in created_at:
        _make_retention_candidate(root, name)
    monkeypatch.setattr(
        database_backup,
        "verify_backup_set",
        lambda path: {"created_at": created_at[path.name].isoformat()},
    )

    result = database_backup.prune_backup_sets(
        root,
        retention_days=90,
        minimum_keep=2,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert [path.name for path in result.eligible] == ["expired-oldest", "expired-older"]
    assert result.deleted == ()
    assert len(result.verified_sets) == 4
    assert all((root / name).is_dir() for name in created_at)


def test_backup_retention_apply_removes_only_verified_expired_sets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "off-host-backups"
    root.mkdir()
    created_at = {
        "newest": datetime(2025, 12, 22, tzinfo=UTC),
        "expired-newer": datetime(2025, 9, 23, tzinfo=UTC),
        "expired-older": datetime(2025, 6, 25, tzinfo=UTC),
        "expired-oldest": datetime(2025, 3, 27, tzinfo=UTC),
    }
    for name in created_at:
        _make_retention_candidate(root, name)
    monkeypatch.setattr(
        database_backup,
        "verify_backup_set",
        lambda path: {"created_at": created_at[path.name].isoformat()},
    )

    result = database_backup.prune_backup_sets(
        root,
        retention_days=90,
        minimum_keep=2,
        apply=True,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert [path.name for path in result.deleted] == ["expired-oldest", "expired-older"]
    assert (root / "newest").is_dir()
    assert (root / "expired-newer").is_dir()
    assert not (root / "expired-older").exists()
    assert not (root / "expired-oldest").exists()


def test_backup_retention_aborts_without_deleting_when_a_bundle_is_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "off-host-backups"
    root.mkdir()
    for name in ("old", "corrupt"):
        _make_retention_candidate(root, name)

    def verify(path: Path) -> dict[str, object]:
        if path.name == "corrupt":
            raise ValueError("checksum mismatch")
        return {"created_at": datetime(2025, 1, 1, tzinfo=UTC).isoformat()}

    monkeypatch.setattr(database_backup, "verify_backup_set", verify)
    with pytest.raises(RuntimeError, match="failed verification"):
        database_backup.prune_backup_sets(
            root,
            retention_days=90,
            minimum_keep=1,
            apply=True,
            now=datetime(2026, 1, 1, tzinfo=UTC),
        )

    assert (root / "old").is_dir()
    assert (root / "corrupt").is_dir()


def test_backup_retention_rejects_source_checkout_paths() -> None:
    with pytest.raises(ValueError, match="outside the source checkout"):
        database_backup.prune_backup_sets(
            database_backup.REPOSITORY_ROOT / "backups",
            retention_days=90,
            minimum_keep=3,
        )


def test_backup_and_restore_outputs_must_be_outside_source_checkout(
    tmp_path: Path,
) -> None:
    checkout_path = database_backup.REPOSITORY_ROOT / "backups" / f"drill-{uuid4()}"

    with pytest.raises(ValueError, match="outside the source checkout"):
        database_backup.create_backup_set(checkout_path)
    with pytest.raises(ValueError, match="outside the source checkout"):
        database_backup.restore_backup_set(
            tmp_path / "unused-backup-set",
            "forgestruct_restore_path_guard",
            checkout_path,
        )


def test_backup_set_cli_dispatches_to_coordinated_operation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_backup_set = Mock()
    monkeypatch.setattr(database_backup, "create_backup_set", create_backup_set)
    destination = tmp_path / "backup-set"
    monkeypatch.setattr(
        sys,
        "argv",
        ["database_backup.py", "backup-set", "--output-directory", str(destination)],
    )

    database_backup.main()

    create_backup_set.assert_called_once_with(destination)


def test_backup_retention_cli_defaults_to_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prune_backup_sets = Mock()
    monkeypatch.setattr(database_backup, "prune_backup_sets", prune_backup_sets)
    backup_root = tmp_path / "off-host-backups"
    monkeypatch.setattr(
        sys,
        "argv",
        ["database_backup.py", "prune-backup-sets", "--root", str(backup_root)],
    )

    database_backup.main()

    prune_backup_sets.assert_called_once_with(
        backup_root,
        retention_days=90,
        minimum_keep=3,
        apply=False,
    )


def test_verify_set_cli_dispatches_to_bundle_verifier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify_backup_set = Mock()
    monkeypatch.setattr(database_backup, "verify_backup_set", verify_backup_set)
    backup_set = tmp_path / "backup-set"
    monkeypatch.setattr(
        sys,
        "argv",
        ["database_backup.py", "verify-set", str(backup_set)],
    )

    database_backup.main()

    verify_backup_set.assert_called_once_with(backup_set)


def test_restore_set_cli_requires_disposable_target_confirmation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    restore_backup_set = Mock()
    monkeypatch.setattr(database_backup, "restore_backup_set", restore_backup_set)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "database_backup.py",
            "restore-set",
            str(tmp_path / "backup-set"),
            "--target-database",
            "forgestruct_restore_drill",
            "--output-directory",
            str(tmp_path / "restored"),
        ],
    )

    with pytest.raises(SystemExit):
        database_backup.main()

    restore_backup_set.assert_not_called()
