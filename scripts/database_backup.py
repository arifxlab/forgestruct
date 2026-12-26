"""Create and verify PostgreSQL or coordinated database/file-storage backups."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import IO
from uuid import uuid4

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPOSITORY_ROOT / "infrastructure" / "docker" / "docker-compose.yml"
RESTORE_DATABASE_PATTERN = re.compile(r"forgestruct_restore_[a-z0-9_]{1,43}\Z")
BACKUP_SET_FORMAT_VERSION = 1
DATABASE_BACKUP_NAME = "database.dump"
STORAGE_ARCHIVE_NAME = "storage.tar.gz"
STAGING_ARCHIVE_NAME = "staging.tar.gz"
BACKUP_MANIFEST_NAME = "manifest.json"
WRITER_SERVICES = frozenset(
    {"api", "registration-worker", "processing-worker", "migrate", "storage-reconciliation"}
)
STOPPED_CONTAINER_STATES = frozenset({"created", "dead", "exited", "removing", "stopped"})
VOLUME_PATHS = {
    "storage": "/var/lib/forgestruct/storage",
    "staging": "/var/lib/forgestruct/staging",
}
ARCHIVE_SCRIPT = """
import os
import stat
import sys
import tarfile

root = sys.argv[1]
if not stat.S_ISDIR(os.lstat(root).st_mode):
    raise SystemExit("Backup source must be a real directory.")
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz", format=tarfile.PAX_FORMAT) as archive:
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directories.sort()
        filenames.sort()
        for name in directories + filenames:
            path = os.path.join(current, name)
            file_mode = os.lstat(path).st_mode
            if not (stat.S_ISDIR(file_mode) or stat.S_ISREG(file_mode)):
                raise SystemExit("Backup volume contains a non-regular filesystem entry.")
            archive.add(path, arcname=os.path.relpath(path, root), recursive=False)
"""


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


def _resolve_outside_source_checkout(path: Path, purpose: str) -> Path:
    requested_path = Path(path).expanduser()
    if requested_path.is_symlink():
        raise ValueError(f"{purpose} must not be a symlink.")
    resolved_path = requested_path.resolve()
    repository_root = REPOSITORY_ROOT.resolve()
    if resolved_path == repository_root or repository_root in resolved_path.parents:
        raise ValueError(f"{purpose} must be outside the source checkout.")
    return resolved_path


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


def _run_for_output(command: list[str]) -> bytes:
    result = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        message = f"Command failed with exit code {result.returncode}."
        if detail:
            message = f"{message} {detail}"
        raise RuntimeError(message)
    return result.stdout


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
            "The restore target must be a new database named forgestruct_restore_<disposable_name>."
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
                "exec pg_restore --no-password --exit-on-error --no-owner "
                '--no-privileges --username="$POSTGRES_USER" --dbname="$1"',
                "forgestruct-restore",
                target_database,
            ),
            stdin=backup,
        )
    print(f"Backup restored into disposable database {target_database!r}.")


def _assert_writer_services_stopped() -> None:
    output = _run_for_output(
        _compose(
            "--profile",
            "ops",
            "--profile",
            "maintenance",
            "ps",
            "--all",
            "--format",
            "json",
        )
    )
    if not output.strip():
        return
    try:
        records = json.loads(output)
    except json.JSONDecodeError:
        try:
            records = [json.loads(line) for line in output.splitlines() if line.strip()]
        except json.JSONDecodeError as error:
            raise RuntimeError("Compose writer service state could not be verified.") from error
    if isinstance(records, dict):
        records = [records]
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise RuntimeError("Compose writer service state could not be verified.")

    for record in records:
        service = record.get("Service") or record.get("service")
        if service not in WRITER_SERVICES:
            continue
        state = str(record.get("State") or record.get("state") or "").lower()
        if state not in STOPPED_CONTAINER_STATES:
            raise RuntimeError(
                "Coordinated backup requires API, migration, worker, and storage maintenance "
                "services to be stopped."
            )


def _archive_volume(path: Path, volume_path: str) -> None:
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Backup artifact already exists: {path}")
    command = _compose(
        "--progress",
        "quiet",
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--entrypoint",
        "python",
        "api",
        "-c",
        ARCHIVE_SCRIPT,
        volume_path,
    )
    try:
        with path.open("xb") as archive:
            _run(command, stdout=archive)
        _verify_volume_archive(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _assert_storage_inventory_consistent() -> None:
    backend_check = (
        "import sys; from backend.app.core.config import get_settings; "
        "backend=get_settings().storage_backend; print(f'Storage backend: {backend}'); "
        "sys.exit(0 if backend == 'local' else 1)"
    )
    _run(
        _compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "python",
            "api",
            "-c",
            backend_check,
        )
    )
    _run(
        _compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "python",
            "api",
            "scripts/storage_write_intent_inventory.py",
            "--require-known-sizes",
        )
    )


def _archive_member_parts(member: tarfile.TarInfo) -> tuple[str, ...]:
    name = member.name
    path = PurePosixPath(name)
    parts = path.parts
    if (
        not name
        or path.is_absolute()
        or not parts
        or any(part in {"", ".", ".."} or ":" in part or "\\" in part for part in parts)
    ):
        raise ValueError("Backup archive contains an unsafe path.")
    if not (member.isdir() or member.isfile()):
        raise ValueError("Backup archive contains a non-regular filesystem entry.")
    return parts


def _verify_volume_archive(path: Path) -> None:
    seen: set[tuple[str, ...]] = set()
    with tarfile.open(path, mode="r:gz") as archive:
        for member in archive:
            parts = _archive_member_parts(member)
            if parts in seen:
                raise ValueError("Backup archive contains duplicate paths.")
            seen.add(parts)
            if member.isfile():
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("Backup archive contains an unreadable file.")
                with source:
                    while source.read(1024 * 1024):
                        pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _artifact_record(path: Path) -> dict[str, int | str]:
    return {
        "filename": path.name,
        "size_bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
    }


def _load_backup_set_manifest(directory: Path) -> dict[str, object]:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Backup set must be a real directory.")
    manifest_path = directory / BACKUP_MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise FileNotFoundError(f"Backup-set manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Backup-set manifest is invalid.") from error
    if (
        not isinstance(manifest, dict)
        or isinstance(manifest.get("format_version"), bool)
        or manifest.get("format_version") != BACKUP_SET_FORMAT_VERSION
        or not isinstance(manifest.get("created_at"), str)
        or manifest.get("consistency_protocol") != "application_writers_stopped"
        or not isinstance(manifest.get("artifacts"), dict)
    ):
        raise ValueError("Backup-set manifest has an unsupported structure or version.")
    artifacts = manifest["artifacts"]
    expected_names = {
        "database": DATABASE_BACKUP_NAME,
        "storage": STORAGE_ARCHIVE_NAME,
        "staging": STAGING_ARCHIVE_NAME,
    }
    if set(artifacts) != set(expected_names):
        raise ValueError("Backup-set manifest does not describe the required artifacts.")
    for artifact_kind, expected_name in expected_names.items():
        item = artifacts[artifact_kind]
        if (
            not isinstance(item, dict)
            or item.get("filename") != expected_name
            or isinstance(item.get("size_bytes"), bool)
            or not isinstance(item.get("size_bytes"), int)
            or item["size_bytes"] < 0
            or not isinstance(item.get("sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) is None
        ):
            raise ValueError("Backup-set manifest contains invalid artifact metadata.")
    return manifest


def verify_backup_set(directory: Path, *, verify_database: bool = True) -> dict[str, object]:
    directory = Path(directory).expanduser()
    if directory.is_symlink():
        raise ValueError("Backup set must not be a symlink.")
    directory = directory.resolve()
    manifest = _load_backup_set_manifest(directory)
    artifacts = manifest["artifacts"]
    assert isinstance(artifacts, dict)
    artifact_paths = {
        "database": directory / DATABASE_BACKUP_NAME,
        "storage": directory / STORAGE_ARCHIVE_NAME,
        "staging": directory / STAGING_ARCHIVE_NAME,
    }
    for artifact_kind, artifact_path in artifact_paths.items():
        metadata = artifacts[artifact_kind]
        assert isinstance(metadata, dict)
        if artifact_path.is_symlink() or not artifact_path.is_file():
            raise FileNotFoundError(f"Backup-set artifact is missing: {artifact_path}")
        if artifact_path.stat().st_size != metadata["size_bytes"]:
            raise ValueError(f"Backup-set artifact size does not match: {artifact_path.name}")
        if _sha256_file(artifact_path) != metadata["sha256"]:
            raise ValueError(f"Backup-set artifact checksum does not match: {artifact_path.name}")
    if verify_database:
        verify_backup(artifact_paths["database"])
    _verify_volume_archive(artifact_paths["storage"])
    _verify_volume_archive(artifact_paths["staging"])
    return manifest


def create_backup_set(directory: Path) -> None:
    requested_directory = Path(directory).expanduser()
    if requested_directory.exists() or requested_directory.is_symlink():
        raise FileExistsError(f"Backup-set destination already exists: {requested_directory}")
    directory = _resolve_outside_source_checkout(requested_directory, "Backup-set destination")
    directory.parent.mkdir(parents=True, exist_ok=True)
    temporary_directory = directory.parent / f".{directory.name}.{uuid4().hex}.partial"
    temporary_directory.mkdir(mode=0o700)
    try:
        _assert_writer_services_stopped()
        _assert_storage_inventory_consistent()
        database_path = temporary_directory / DATABASE_BACKUP_NAME
        storage_path = temporary_directory / STORAGE_ARCHIVE_NAME
        staging_path = temporary_directory / STAGING_ARCHIVE_NAME
        create_backup(database_path)
        _assert_writer_services_stopped()
        _archive_volume(storage_path, VOLUME_PATHS["storage"])
        _assert_writer_services_stopped()
        _archive_volume(staging_path, VOLUME_PATHS["staging"])
        _assert_writer_services_stopped()
        manifest: dict[str, object] = {
            "format_version": BACKUP_SET_FORMAT_VERSION,
            "created_at": datetime.now(UTC).isoformat(),
            "consistency_protocol": "application_writers_stopped",
            "artifacts": {
                "database": _artifact_record(database_path),
                "storage": _artifact_record(storage_path),
                "staging": _artifact_record(staging_path),
            },
        }
        with (temporary_directory / BACKUP_MANIFEST_NAME).open(
            "x",
            encoding="utf-8",
            newline="\n",
        ) as manifest_file:
            json.dump(manifest, manifest_file, ensure_ascii=False, indent=2, sort_keys=True)
            manifest_file.write("\n")
        verify_backup_set(temporary_directory)
        if directory.exists() or directory.is_symlink():
            raise FileExistsError(f"Backup-set destination already exists: {directory}")
        os.rename(temporary_directory, directory)
    except Exception:
        if temporary_directory.is_dir() and not temporary_directory.is_symlink():
            shutil.rmtree(temporary_directory)
        raise
    print(f"Coordinated backup set verified: {directory}")


def _extract_volume_archive(path: Path, destination: Path) -> None:
    seen: set[tuple[str, ...]] = set()
    with tarfile.open(path, mode="r:gz") as archive:
        for member in archive:
            parts = _archive_member_parts(member)
            if parts in seen:
                raise ValueError("Backup archive contains duplicate paths.")
            seen.add(parts)
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True, mode=0o700)
                continue
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError("Backup archive contains an unreadable file.")
            descriptor = os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            with source, os.fdopen(descriptor, "wb") as restored_file:
                shutil.copyfileobj(source, restored_file, length=1024 * 1024)


def restore_backup_set(directory: Path, target_database: str, output_directory: Path) -> None:
    if not RESTORE_DATABASE_PATTERN.fullmatch(target_database):
        raise ValueError(
            "The restore target must be a new database named forgestruct_restore_<disposable_name>."
        )
    backup_directory = Path(directory).expanduser()
    requested_output_directory = Path(output_directory).expanduser()
    if requested_output_directory.exists() or requested_output_directory.is_symlink():
        raise FileExistsError(f"Restore directory already exists: {requested_output_directory}")
    if backup_directory.is_symlink():
        raise ValueError("Backup set must not be a symlink.")
    backup_directory = backup_directory.resolve()
    output_directory = _resolve_outside_source_checkout(
        requested_output_directory,
        "Restore directory",
    )
    if backup_directory == output_directory or backup_directory in output_directory.parents:
        raise ValueError("Restore directory cannot be inside the backup set.")
    manifest = verify_backup_set(backup_directory)
    artifacts = manifest["artifacts"]
    assert isinstance(artifacts, dict)
    output_directory.parent.mkdir(parents=True, exist_ok=True)
    temporary_directory = output_directory.parent / (
        f".{output_directory.name}.{uuid4().hex}.partial"
    )
    temporary_directory.mkdir(mode=0o700)
    try:
        storage_path = temporary_directory / "storage"
        staging_path = temporary_directory / "staging"
        storage_path.mkdir()
        staging_path.mkdir()
        _extract_volume_archive(backup_directory / STORAGE_ARCHIVE_NAME, storage_path)
        _extract_volume_archive(backup_directory / STAGING_ARCHIVE_NAME, staging_path)
        restore_backup(backup_directory / DATABASE_BACKUP_NAME, target_database)
        if output_directory.exists() or output_directory.is_symlink():
            raise FileExistsError(f"Restore directory already exists: {output_directory}")
        os.rename(temporary_directory, output_directory)
    except Exception:
        if temporary_directory.is_dir() and not temporary_directory.is_symlink():
            shutil.rmtree(temporary_directory)
        raise
    print(
        f"Backup set restored into disposable database {target_database!r} and "
        f"file roots under {output_directory}."
    )


@dataclass(frozen=True, slots=True)
class BackupSetRetentionResult:
    verified_sets: tuple[Path, ...]
    eligible: tuple[Path, ...]
    deleted: tuple[Path, ...]
    skipped_unrecognized: tuple[Path, ...]


def prune_backup_sets(
    root: Path,
    *,
    retention_days: int,
    minimum_keep: int,
    apply: bool = False,
    now: datetime | None = None,
) -> BackupSetRetentionResult:
    if (
        isinstance(retention_days, bool)
        or not isinstance(retention_days, int)
        or retention_days < 1
    ):
        raise ValueError("Retention days must be a positive integer.")
    if isinstance(minimum_keep, bool) or not isinstance(minimum_keep, int) or minimum_keep < 1:
        raise ValueError("Minimum keep must be at least one backup set.")
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("Retention time must include a timezone.")

    requested_root = Path(root).expanduser()
    root_directory = _resolve_outside_source_checkout(requested_root, "Backup retention root")
    if not root_directory.is_dir():
        raise FileNotFoundError(f"Backup retention root does not exist: {root_directory}")

    verified: list[tuple[Path, datetime, str]] = []
    invalid: list[Path] = []
    skipped_unrecognized: list[Path] = []
    expected_members = {
        BACKUP_MANIFEST_NAME,
        DATABASE_BACKUP_NAME,
        STORAGE_ARCHIVE_NAME,
        STAGING_ARCHIVE_NAME,
    }
    for candidate in sorted(root_directory.iterdir(), key=lambda path: path.name):
        if candidate.is_symlink() or not candidate.is_dir():
            skipped_unrecognized.append(candidate)
            continue
        if not (candidate / BACKUP_MANIFEST_NAME).exists():
            skipped_unrecognized.append(candidate)
            continue
        try:
            if {member.name for member in candidate.iterdir()} != expected_members:
                raise ValueError("Backup set contains unexpected directory members.")
            manifest = verify_backup_set(candidate)
            created_at = datetime.fromisoformat(str(manifest["created_at"]))
            if created_at.tzinfo is None or created_at.utcoffset() is None:
                raise ValueError("Backup-set creation time must include a timezone.")
            manifest_digest = _sha256_file(candidate / BACKUP_MANIFEST_NAME)
        except Exception:
            invalid.append(candidate)
            continue
        verified.append((candidate, created_at.astimezone(UTC), manifest_digest))

    if invalid:
        raise RuntimeError(
            f"Retention aborted; {len(invalid)} backup-set directory(s) failed verification."
        )

    cutoff = current_time.astimezone(UTC) - timedelta(days=retention_days)
    remaining = len(verified)
    eligible: list[tuple[Path, datetime, str]] = []
    for backup_entry in sorted(verified, key=lambda item: (item[1], item[0].name)):
        if backup_entry[1] >= cutoff or remaining <= minimum_keep:
            continue
        eligible.append(backup_entry)
        remaining -= 1

    deleted: list[Path] = []
    if apply:
        for backup_path, created_at, manifest_digest in eligible:
            if backup_path.is_symlink() or backup_path.parent != root_directory:
                raise RuntimeError("Backup-set path changed during retention.")
            manifest = verify_backup_set(backup_path)
            if (
                datetime.fromisoformat(str(manifest["created_at"])).astimezone(UTC) != created_at
                or _sha256_file(backup_path / BACKUP_MANIFEST_NAME) != manifest_digest
            ):
                raise RuntimeError("Backup set changed after retention planning.")
        for backup_path, _created_at, _manifest_digest in eligible:
            shutil.rmtree(backup_path)
            deleted.append(backup_path)

    result = BackupSetRetentionResult(
        verified_sets=tuple(item[0] for item in verified),
        eligible=tuple(item[0] for item in eligible),
        deleted=tuple(deleted),
        skipped_unrecognized=tuple(skipped_unrecognized),
    )
    print(f"Verified backup sets: {len(result.verified_sets)}")
    print(f"Backup sets eligible for retention pruning: {len(result.eligible)}")
    print(f"Unrecognized entries preserved: {len(result.skipped_unrecognized)}")
    if apply:
        print(f"Backup sets deleted: {len(result.deleted)}")
    else:
        print("Dry run only; no backup set was deleted. Pass --apply after reviewing the plan.")
    for eligible_backup in result.eligible:
        print(f"Eligible backup set: {eligible_backup}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manage database-only dumps or coordinated database/storage/staging sets."
    )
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

    backup_set_parser = commands.add_parser(
        "backup-set",
        help="Create a coordinated database, persistent-storage, and staging backup set.",
    )
    backup_set_parser.add_argument("--output-directory", type=Path, required=True)

    verify_set_parser = commands.add_parser(
        "verify-set",
        help="Verify the checksums and contents of a coordinated backup set.",
    )
    verify_set_parser.add_argument("backup_set", type=Path)

    restore_set_parser = commands.add_parser(
        "restore-set",
        help="Restore a backup set into a new database and fresh storage directories.",
    )
    restore_set_parser.add_argument("backup_set", type=Path)
    restore_set_parser.add_argument("--target-database", required=True)
    restore_set_parser.add_argument("--output-directory", type=Path, required=True)
    restore_set_parser.add_argument("--confirm-disposable-target", action="store_true")

    prune_parser = commands.add_parser(
        "prune-backup-sets",
        help="Plan or apply retention to verified backup sets in an external directory.",
    )
    prune_parser.add_argument("--root", type=Path, required=True)
    prune_parser.add_argument("--retention-days", type=int, default=90)
    prune_parser.add_argument("--minimum-keep", type=int, default=3)
    prune_parser.add_argument("--apply", action="store_true")

    publish_s3_parser = commands.add_parser(
        "publish-s3-set",
        help="Publish a verified backup set to an S3-compatible off-host bucket.",
    )
    publish_s3_parser.add_argument("backup_set", type=Path)
    publish_s3_parser.add_argument("--bucket", required=True)
    publish_s3_parser.add_argument("--prefix", default="forgestruct-backups")
    publish_s3_parser.add_argument("--set-id")
    publish_s3_parser.add_argument("--region")
    publish_s3_parser.add_argument("--endpoint-url")
    publish_s3_parser.add_argument("--server-side-encryption", choices=("AES256", "aws:kms"))
    publish_s3_parser.add_argument("--kms-key-id")

    download_s3_parser = commands.add_parser(
        "download-s3-set",
        help="Download and locally verify an S3-compatible backup set.",
    )
    download_s3_parser.add_argument("--bucket", required=True)
    download_s3_parser.add_argument("--prefix", default="forgestruct-backups")
    download_s3_parser.add_argument("--set-id", required=True)
    download_s3_parser.add_argument("--output-directory", type=Path, required=True)
    download_s3_parser.add_argument("--region")
    download_s3_parser.add_argument("--endpoint-url")

    arguments = parser.parse_args()
    try:
        if arguments.operation == "backup":
            create_backup(arguments.output)
        elif arguments.operation == "verify":
            verify_backup(arguments.backup)
            print(f"Backup archive is valid: {arguments.backup}")
        elif arguments.operation == "restore":
            if not arguments.confirm_disposable_target:
                parser.error("restore requires --confirm-disposable-target.")
            restore_backup(arguments.backup, arguments.target_database)
        elif arguments.operation == "backup-set":
            create_backup_set(arguments.output_directory)
        elif arguments.operation == "verify-set":
            verify_backup_set(arguments.backup_set)
            print(f"Coordinated backup set is valid: {arguments.backup_set}")
        elif arguments.operation == "prune-backup-sets":
            prune_backup_sets(
                arguments.root,
                retention_days=arguments.retention_days,
                minimum_keep=arguments.minimum_keep,
                apply=arguments.apply,
            )
        elif arguments.operation == "publish-s3-set":
            from scripts.backup_set_s3 import S3BackupSetRepository

            repository = S3BackupSetRepository(
                bucket=arguments.bucket,
                prefix=arguments.prefix,
                region_name=arguments.region,
                endpoint_url=arguments.endpoint_url,
                server_side_encryption=arguments.server_side_encryption,
                kms_key_id=arguments.kms_key_id,
            )
            print(
                repository.publish(
                    arguments.backup_set,
                    set_id=arguments.set_id,
                )
            )
        elif arguments.operation == "download-s3-set":
            from scripts.backup_set_s3 import S3BackupSetRepository

            repository = S3BackupSetRepository(
                bucket=arguments.bucket,
                prefix=arguments.prefix,
                region_name=arguments.region,
                endpoint_url=arguments.endpoint_url,
            )
            print(
                repository.download(
                    arguments.set_id,
                    arguments.output_directory,
                )
            )
        else:
            if not arguments.confirm_disposable_target:
                parser.error("restore-set requires --confirm-disposable-target.")
            restore_backup_set(
                arguments.backup_set,
                arguments.target_database,
                arguments.output_directory,
            )
    except (FileNotFoundError, OSError, RuntimeError, ValueError, tarfile.TarError) as error:
        print(f"Backup operation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
