from pathlib import Path
from unittest.mock import Mock

import pytest
from scripts import database_backup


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
