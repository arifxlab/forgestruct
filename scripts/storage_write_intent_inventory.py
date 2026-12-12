"""Inventory local storage artifacts and optionally record orphan intents."""

import argparse
import asyncio
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from backend.app.filesystem_gates import (
    FileSystemGate,
    acquire_filesystem_gates,
    hold_filesystem_gate,
    run_blocking_to_completion,
)
from backend.app.models.enums import StorageWriteIntentObjectKind


@dataclass(frozen=True, slots=True)
class PhysicalObject:
    backend: str
    object_kind: StorageWriteIntentObjectKind
    object_key: str
    path: Path


@dataclass(frozen=True, slots=True)
class FilesystemInventory:
    objects: tuple[PhysicalObject, ...]
    unclassified_paths: tuple[Path, ...]


_TEMPORARY_STORAGE_NAME = re.compile(r"(?:\.upload-|\.forgestruct-copy-).+\.tmp\Z")


def _real_directory_entries(directory: Path) -> list[Path]:
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(mode):
        raise RuntimeError(f"Inventory path is not a real directory: {directory}")
    return sorted(directory.iterdir(), key=lambda path: path.name)


def _validate_directory_or_missing(directory: Path) -> None:
    try:
        mode = directory.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        raise RuntimeError(f"Inventory path is not a real directory: {directory}")


def _canonical_uuid(value: str) -> str | None:
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None
    return str(parsed) if value == str(parsed) else None


def _object_gate(
    storage_root: Path,
    staging_root: Path,
    object_kind: StorageWriteIntentObjectKind,
    object_key: str,
) -> FileSystemGate:
    if object_kind in (
        StorageWriteIntentObjectKind.STAGING_INCOMING,
        StorageWriteIntentObjectKind.STAGING_READY,
    ):
        return FileSystemGate(staging_root, "local-staging-object", object_key)
    if object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
        return FileSystemGate(storage_root, "local-storage-object", object_key)
    if object_kind == StorageWriteIntentObjectKind.STORAGE_TEMPORARY:
        if object_key.startswith(".upload-") and object_key.endswith(".tmp"):
            parent_key = _canonical_uuid(object_key[len(".upload-") : -len(".tmp")])
            if parent_key is not None:
                return FileSystemGate(storage_root, "local-storage-object", parent_key)
        if object_key.startswith(".forgestruct-copy-"):
            return FileSystemGate(
                storage_root,
                "local-storage-copy-temporary",
                object_key,
            )
        return FileSystemGate(storage_root, "local-storage-legacy-temporary", object_key)
    return FileSystemGate(storage_root, "local-inventory-object", f"{object_kind}:{object_key}")


def _locked_lstat(
    path: Path,
    gate: FileSystemGate,
) -> int | None:
    with acquire_filesystem_gates((gate,)):
        try:
            return path.lstat().st_mode
        except FileNotFoundError:
            return None


def inventory_local_objects(
    storage_root: str | Path,
    staging_root: str | Path,
) -> FilesystemInventory:
    """List recognized durable paths without following symlinks or deleting files."""

    storage_root = Path(storage_root)
    staging_root = Path(staging_root)
    _validate_directory_or_missing(storage_root)
    _validate_directory_or_missing(staging_root)
    objects: list[PhysicalObject] = []
    unclassified: list[Path] = []

    for path in _real_directory_entries(storage_root):
        storage_key = _canonical_uuid(path.name)
        if storage_key is not None:
            object_kind = StorageWriteIntentObjectKind.PERSISTENT_STORAGE
            object_key = storage_key
        elif _TEMPORARY_STORAGE_NAME.fullmatch(path.name):
            object_kind = StorageWriteIntentObjectKind.STORAGE_TEMPORARY
            object_key = path.name
        else:
            unclassified.append(path)
            continue

        mode = _locked_lstat(
            path,
            _object_gate(storage_root, staging_root, object_kind, object_key),
        )
        if mode is None:
            continue
        if not stat.S_ISREG(mode):
            unclassified.append(path)
            continue
        objects.append(PhysicalObject("local", object_kind, object_key, path))

    for directory_name, object_kind, suffix in (
        (
            "incoming",
            StorageWriteIntentObjectKind.STAGING_INCOMING,
            ".part",
        ),
        ("ready", StorageWriteIntentObjectKind.STAGING_READY, ""),
    ):
        directory = staging_root / directory_name
        for path in _real_directory_entries(directory):
            name = path.name
            key_candidate = name[: -len(suffix)] if suffix else name
            staging_key = _canonical_uuid(key_candidate)
            if staging_key is None:
                unclassified.append(path)
                continue
            mode = _locked_lstat(
                path,
                _object_gate(storage_root, staging_root, object_kind, staging_key),
            )
            if mode is None:
                continue
            if not stat.S_ISREG(mode):
                unclassified.append(path)
                continue
            objects.append(PhysicalObject("local", object_kind, staging_key, path))

    return FilesystemInventory(
        objects=tuple(sorted(objects, key=lambda item: (item.object_kind.value, item.object_key))),
        unclassified_paths=tuple(sorted(unclassified)),
    )


async def run_inventory(*, record_orphans: bool) -> int:
    from backend.app.core.config import get_settings
    from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
    from backend.app.models.enums import StorageWriteIntentState
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from sqlalchemy import select

    settings = get_settings()
    if settings.storage_backend != "local":
        raise RuntimeError("The local inventory command supports only the local storage backend.")

    inventory = inventory_local_objects(
        settings.storage_local_path,
        settings.staging_local_path,
    )
    untracked_count = 0
    recorded_count = 0
    missing_published: list[tuple[str, str, str]] = []

    try:
        async with AsyncSessionFactory() as session:
            async with session.begin():
                rows = (
                    await session.execute(
                        select(
                            StorageWriteIntent.backend,
                            StorageWriteIntent.object_kind,
                            StorageWriteIntent.object_key,
                            StorageWriteIntent.state,
                        ).where(StorageWriteIntent.backend == "local")
                    )
                ).all()

            known = {
                (backend, object_kind.value, object_key)
                for backend, object_kind, object_key, _ in rows
            }
            untracked = [
                item
                for item in inventory.objects
                if (item.backend, item.object_kind.value, item.object_key) not in known
            ]
            untracked_count = len(untracked)
            if record_orphans:
                storage_root = Path(settings.storage_local_path).resolve()
                staging_root = Path(settings.staging_local_path).resolve()
                for item in untracked:
                    gate = _object_gate(
                        storage_root,
                        staging_root,
                        item.object_kind,
                        item.object_key,
                    )
                    async with hold_filesystem_gate(gate):
                        try:
                            mode = await run_blocking_to_completion(
                                lambda object_path=item.path: object_path.lstat().st_mode
                            )
                        except FileNotFoundError:
                            continue
                        if not stat.S_ISREG(mode):
                            continue
                        async with session.begin():
                            existing_id = await session.scalar(
                                select(StorageWriteIntent.id).where(
                                    StorageWriteIntent.backend == item.backend,
                                    StorageWriteIntent.object_kind == item.object_kind,
                                    StorageWriteIntent.object_key == item.object_key,
                                )
                            )
                            if existing_id is None:
                                session.add(
                                    StorageWriteIntent(
                                        backend=item.backend,
                                        object_kind=item.object_kind,
                                        object_key=item.object_key,
                                        is_orphan_cleanup=True,
                                        state=StorageWriteIntentState.RESERVED,
                                    )
                                )
                                recorded_count += 1

            present = {
                (item.backend, item.object_kind.value, item.object_key)
                for item in inventory.objects
            }
            missing_published = [
                (backend, object_kind.value, object_key)
                for backend, object_kind, object_key, state in rows
                if state == StorageWriteIntentState.PUBLISHED
                and (backend, object_kind.value, object_key) not in present
            ]

        print(f"Recognized physical objects: {len(inventory.objects)}")
        print(f"Untracked physical objects: {untracked_count}")
        if record_orphans:
            print(f"Orphan-cleanup intents recorded: {recorded_count}")
        else:
            print("No database changes made; pass --record-orphans to record untracked objects.")
        print(f"Published intents with no physical object: {len(missing_published)}")
        print(f"Unclassified filesystem paths: {len(inventory.unclassified_paths)}")
        for path in inventory.unclassified_paths:
            print(f"Unclassified: {path}")
        for backend, object_kind, object_key in missing_published:
            print(f"Missing published object: {backend}/{object_kind}/{object_key}")

        return int(bool(inventory.unclassified_paths or missing_published))
    finally:
        await dispose_database_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--record-orphans",
        action="store_true",
        help="Persist recognized but untracked paths as orphan-cleanup intents.",
    )
    arguments = parser.parse_args()
    raise SystemExit(asyncio.run(run_inventory(record_orphans=arguments.record_orphans)))


if __name__ == "__main__":
    main()
