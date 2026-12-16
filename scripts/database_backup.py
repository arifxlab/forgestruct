"""Create, inspect, and safely restore PostgreSQL custom-format backups."""

import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import IO

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPOSITORY_ROOT / "infrastructure" / "docker" / "docker-compose.yml"
RESTORE_DATABASE_PATTERN = re.compile(r"forgestruct_restore_[a-z0-9_]{1,43}\Z")


def _compose(*arguments: str) -> list[str]:
    command = ["docker", "compose"]
    configured_env_file = os.environ.get("FORGESTRUCT_ENV_FILE")
    if configured_env_file:
        env_file = Path(configured_env_file)
        if not env_file.is_absolute():
            env_file = COMPOSE_FILE.parent / env_file
        command.extend(("--env-file", str(env_file.resolve())))
    command.extend(("-f", str(COMPOSE_FILE), *arguments))
    return command


def _run(
    command: list[str],
    *,
    stdin: IO[bytes] | None = None,
    stdout: IO[bytes] | int | None = None,
) -> None:
    result = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        stdin=stdin,
        stdout=stdout,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        message = f"Command failed with exit code {result.returncode}."
        if detail:
            message = f"{message} {detail}"
        raise RuntimeError(message)


def verify_backup(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Backup file does not exist: {path}")
    with path.open("rb") as backup:
        _run(
            _compose(
                "exec",
                "-T",
                "postgres",
                "sh",
                "-c",
                "exec pg_restore --no-password --list",
            ),
            stdin=backup,
            stdout=subprocess.DEVNULL,
        )


def create_backup(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = _compose(
        "exec",
        "-T",
        "postgres",
        "sh",
        "-c",
        'exec pg_dump --no-password --format=custom --username="$POSTGRES_USER" "$POSTGRES_DB"',
    )
    created = False
    try:
        with path.open("xb") as backup:
            created = True
            _run(command, stdout=backup)
        verify_backup(path)
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        raise

    digest = hashlib.sha256()
    with path.open("rb") as backup:
        for chunk in iter(lambda: backup.read(1024 * 1024), b""):
            digest.update(chunk)
    print(f"Backup verified: {path} ({path.stat().st_size} bytes, sha256 {digest.hexdigest()})")


def restore_backup(path: Path, target_database: str) -> None:
    if not RESTORE_DATABASE_PATTERN.fullmatch(target_database):
        raise ValueError(
            "The restore target must be a new database named "
            "forgestruct_restore_<disposable_name>."
        )
    verify_backup(path)
    _run(
        _compose(
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            'test "$1" != "$POSTGRES_DB" && exec createdb --no-password '
            '--username="$POSTGRES_USER" --maintenance-db=postgres "$1"',
            "forgestruct-restore",
            target_database,
        )
    )
    with path.open("rb") as backup:
        _run(
            _compose(
                "exec",
                "-T",
                "postgres",
                "sh",
                "-c",
                'exec pg_restore --no-password --exit-on-error --no-owner '
                '--no-privileges --username="$POSTGRES_USER" --dbname="$1"',
                "forgestruct-restore",
                target_database,
            ),
            stdin=backup,
        )
    print(f"Backup restored into disposable database {target_database!r}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)

    backup_parser = commands.add_parser("backup", help="Create and verify a custom-format backup.")
    backup_parser.add_argument("--output", type=Path, required=True)

    verify_parser = commands.add_parser(
        "verify",
        help="Check a backup archive without restoring it.",
    )
    verify_parser.add_argument("backup", type=Path)

    restore_parser = commands.add_parser(
        "restore",
        help="Restore into a new, explicitly named disposable database.",
    )
    restore_parser.add_argument("backup", type=Path)
    restore_parser.add_argument("--target-database", required=True)
    restore_parser.add_argument("--confirm-disposable-target", action="store_true")

    arguments = parser.parse_args()
    try:
        if arguments.operation == "backup":
            create_backup(arguments.output)
        elif arguments.operation == "verify":
            verify_backup(arguments.backup)
            print(f"Backup archive is valid: {arguments.backup}")
        else:
            if not arguments.confirm_disposable_target:
                parser.error("restore requires --confirm-disposable-target.")
            restore_backup(arguments.backup, arguments.target_database)
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        print(f"Database operation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()