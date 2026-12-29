"""Inventory local storage artifacts and optionally record orphan intents."""

import argparse
import asyncio
import logging
import re
import signal
import stat
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.app.filesystem_gates import (
    FileSystemGate,
    acquire_filesystem_gates,
    hold_filesystem_gate,
    run_blocking_to_completion,
)
from backend.app.models.enums import StorageWriteIntentObjectKind, StorageWriteIntentState
from backend.app.services.storage_findings import ReconciliationCounts, StoredObject

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PhysicalObject:
    backend: str
    object_kind: StorageWriteIntentObjectKind
    object_key: str
    path: Path
    size_bytes: int


@dataclass(frozen=True, slots=True)
class FilesystemInventory:
    objects: tuple[PhysicalObject, ...]
    unclassified_paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class _IntentReferences:
    asset_locations: frozenset[tuple[str, str]] = frozenset()
    registration_locations: frozenset[tuple[str, str]] = frozenset()
    registration_staging_locations: frozenset[tuple[str, str]] = frozenset()
    completed_registration_ids: frozenset[UUID] = frozenset()
    transformation_locations: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True, slots=True)
class CleanupIntentIdentity:
    backend: str
    object_kind: StorageWriteIntentObjectKind
    object_key: str


@dataclass(frozen=True, slots=True)
class OrphanCleanupResult:
    candidates: tuple[CleanupIntentIdentity, ...]
    purged: tuple[CleanupIntentIdentity, ...]
    skipped: tuple[CleanupIntentIdentity, ...]
    failed: tuple[CleanupIntentIdentity, ...]
    unclassified_paths: tuple[Path, ...]
    missing_published: tuple[tuple[str, str, str], ...]
    missing_assets: tuple[tuple[str, str], ...]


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
) -> tuple[int, int] | None:
    with acquire_filesystem_gates((gate,)):
        try:
            file_info = path.lstat()
            return file_info.st_mode, file_info.st_size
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

        file_info = _locked_lstat(
            path,
            _object_gate(storage_root, staging_root, object_kind, object_key),
        )
        if file_info is None:
            continue
        mode, size_bytes = file_info
        if not stat.S_ISREG(mode):
            unclassified.append(path)
            continue
        objects.append(PhysicalObject("local", object_kind, object_key, path, size_bytes))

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
            file_info = _locked_lstat(
                path,
                _object_gate(storage_root, staging_root, object_kind, staging_key),
            )
            if file_info is None:
                continue
            mode, size_bytes = file_info
            if not stat.S_ISREG(mode):
                unclassified.append(path)
                continue
            objects.append(PhysicalObject("local", object_kind, staging_key, path, size_bytes))

    return FilesystemInventory(
        objects=tuple(sorted(objects, key=lambda item: (item.object_kind.value, item.object_key))),
        unclassified_paths=tuple(sorted(unclassified)),
    )


def _intent_has_reference(intent: Any, references: _IntentReferences) -> bool:
    location = (intent.backend, intent.object_key)
    if intent.object_kind in (
        StorageWriteIntentObjectKind.STAGING_INCOMING,
        StorageWriteIntentObjectKind.STAGING_READY,
    ):
        operation_id = getattr(intent, "registration_operation_id", None)
        if operation_id is not None:
            return operation_id not in references.completed_registration_ids
        if getattr(intent, "file_asset_id", None) is not None:
            return True
        return location in references.registration_staging_locations

    if any(
        getattr(intent, field) is not None
        for field in ("file_asset_id", "registration_operation_id", "transformation_id")
    ):
        return True

    if intent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
        return location in (
            references.asset_locations
            | references.registration_locations
            | references.transformation_locations
        )

    if intent.object_kind == StorageWriteIntentObjectKind.STORAGE_TEMPORARY:
        if intent.object_key.startswith(".upload-") and intent.object_key.endswith(".tmp"):
            parent_key = _canonical_uuid(intent.object_key[len(".upload-") : -len(".tmp")])
            if parent_key is not None:
                parent = (intent.backend, parent_key)
                return parent in (
                    references.asset_locations
                    | references.registration_locations
                    | references.transformation_locations
                )
        return False

    return True


def _is_cleanup_candidate(
    intent: Any,
    references: _IntentReferences,
    now: datetime,
    minimum_age: timedelta,
) -> bool:
    if intent.object_kind not in {
        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
        StorageWriteIntentObjectKind.STAGING_INCOMING,
        StorageWriteIntentObjectKind.STAGING_READY,
    }:
        return False

    completed_registration_staging = (
        intent.object_kind
        in (
            StorageWriteIntentObjectKind.STAGING_INCOMING,
            StorageWriteIntentObjectKind.STAGING_READY,
        )
        and getattr(intent, "registration_operation_id", None)
        in references.completed_registration_ids
    )
    if (
        not intent.is_orphan_cleanup and not completed_registration_staging
    ) or _intent_has_reference(intent, references):
        return False

    if intent.state == StorageWriteIntentState.PURGE_PENDING:
        return True
    if intent.state not in {
        StorageWriteIntentState.RESERVED,
        StorageWriteIntentState.WRITING,
        StorageWriteIntentState.PUBLISHED,
    }:
        return False
    eligible_at = intent.published_at if completed_registration_staging else intent.updated_at
    return bool(eligible_at is not None and eligible_at <= now - minimum_age)


async def _load_intent_references(session: Any) -> _IntentReferences:
    from backend.app.models.enums import FileAssetStatus, FileRegistrationStatus
    from backend.app.models.file_asset import FileAsset
    from backend.app.models.file_registration_operation import FileRegistrationOperation
    from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
    from sqlalchemy import select

    asset_rows = (
        await session.execute(
            select(FileAsset.storage_backend, FileAsset.storage_key).where(
                FileAsset.status != FileAssetStatus.DELETED
            )
        )
    ).all()
    registration_rows = (
        await session.execute(
            select(
                FileRegistrationOperation.storage_backend,
                FileRegistrationOperation.storage_key,
                FileRegistrationOperation.staging_key,
                FileRegistrationOperation.id,
                FileRegistrationOperation.status,
            )
        )
    ).all()
    transformation_ids = (await session.scalars(select(XlsxCsvTransformation.id))).all()
    # No worker reads the staged content of these registrations any more.
    finished = {FileRegistrationStatus.COMPLETED, FileRegistrationStatus.DISCARDED}

    return _IntentReferences(
        asset_locations=frozenset(
            (backend, key) for backend, key in asset_rows if backend is not None and key is not None
        ),
        registration_locations=frozenset(
            (backend, key)
            for backend, key, _staging_key, _operation_id, _operation_status in registration_rows
            if backend is not None and key is not None
        ),
        registration_staging_locations=frozenset(
            ("local", staging_key)
            for _backend, _key, staging_key, _operation_id, operation_status in registration_rows
            if staging_key is not None and operation_status not in finished
        ),
        completed_registration_ids=frozenset(
            operation_id
            for _backend, _key, _staging_key, operation_id, operation_status in registration_rows
            if operation_status in finished
        ),
        transformation_locations=frozenset(
            ("local", str(transformation_id)) for transformation_id in transformation_ids
        ),
    )


async def _read_database_inventory(
    session: Any,
    inventory: FilesystemInventory,
    minimum_age: timedelta,
) -> tuple[
    list[Any],
    list[PhysicalObject],
    list[tuple[str, str, str]],
    list[tuple[str, str]],
    list[CleanupIntentIdentity],
]:
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from sqlalchemy import func, select

    intents = list(
        (
            await session.scalars(
                select(StorageWriteIntent)
                .where(StorageWriteIntent.backend == "local")
                .order_by(StorageWriteIntent.id)
            )
        ).all()
    )
    references = await _load_intent_references(session)
    now = await session.scalar(select(func.clock_timestamp()))
    if now is None:
        raise RuntimeError("PostgreSQL did not return the current timestamp.")

    known = {(intent.backend, intent.object_kind.value, intent.object_key) for intent in intents}
    present = {
        (item.backend, item.object_kind.value, item.object_key) for item in inventory.objects
    }
    untracked = [
        item
        for item in inventory.objects
        if (item.backend, item.object_kind.value, item.object_key) not in known
    ]
    missing_published = [
        (intent.backend, intent.object_kind.value, intent.object_key)
        for intent in intents
        if intent.state == StorageWriteIntentState.PUBLISHED
        and (intent.backend, intent.object_kind.value, intent.object_key) not in present
    ]
    missing_assets = [
        (backend, key)
        for backend, key in references.asset_locations
        if backend == "local"
        if (backend, StorageWriteIntentObjectKind.PERSISTENT_STORAGE.value, key) not in present
    ]
    candidates = [
        CleanupIntentIdentity(intent.backend, intent.object_kind, intent.object_key)
        for intent in intents
        if _is_cleanup_candidate(intent, references, now, minimum_age)
    ]
    return intents, untracked, missing_published, missing_assets, candidates


async def _record_reconciled_intent_size(
    session_factory: Any,
    identity: CleanupIntentIdentity,
    size_bytes: int,
) -> bool:
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from sqlalchemy import select

    if size_bytes < 0:
        raise ValueError("Reconciled storage size cannot be negative.")
    async with session_factory() as session, session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == identity.backend,
                StorageWriteIntent.object_kind == identity.object_kind,
                StorageWriteIntent.object_key == identity.object_key,
            )
            .with_for_update()
        )
        if (
            intent is None
            or intent.object_kind
            not in (
                StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntentObjectKind.STAGING_INCOMING,
                StorageWriteIntentObjectKind.STAGING_READY,
            )
            or intent.state == StorageWriteIntentState.PURGED
            or intent.size_bytes is not None
        ):
            return False
        intent.size_bytes = size_bytes
        return True


async def _reconcile_unknown_intent_sizes(
    session_factory: Any,
    identities: tuple[CleanupIntentIdentity, ...],
    inventory: FilesystemInventory,
    storage_root: Path,
    staging_root: Path,
) -> tuple[int, int]:
    objects_by_identity = {
        (item.backend, item.object_kind, item.object_key): item for item in inventory.objects
    }
    reconciled_count = 0
    unresolved_count = 0

    for identity in identities:
        item = objects_by_identity.get(
            (identity.backend, identity.object_kind, identity.object_key)
        )
        if item is None:
            unresolved_count += 1
            continue

        gate = _object_gate(
            storage_root,
            staging_root,
            item.object_kind,
            item.object_key,
        )
        object_path = item.path
        async with hold_filesystem_gate(gate):
            try:
                file_info = await run_blocking_to_completion(lambda path=object_path: path.lstat())
            except FileNotFoundError:
                unresolved_count += 1
                continue
            if not stat.S_ISREG(file_info.st_mode):
                unresolved_count += 1
                continue
            if await _record_reconciled_intent_size(
                session_factory,
                identity,
                file_info.st_size,
            ):
                reconciled_count += 1

    return reconciled_count, unresolved_count


async def _transition_orphan_intent(
    session_factory: Any,
    identity: CleanupIntentIdentity,
    minimum_age: timedelta,
    incoming_size: int | None = None,
) -> bool:
    from backend.app.models.enums import StorageWriteIntentState
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from backend.app.services.staging_quota import lock_staging_accounting
    from backend.app.services.storage_write_intents import (
        account_for_incoming_staging,
        lock_staging_owner,
    )
    from sqlalchemy import func, select

    closes_ready = identity.object_kind == StorageWriteIntentObjectKind.STAGING_READY
    async with session_factory() as session, session.begin():
        if closes_ready:
            await lock_staging_owner(session, identity.object_key, backend=identity.backend)
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == identity.backend,
                StorageWriteIntent.object_kind == identity.object_kind,
                StorageWriteIntent.object_key == identity.object_key,
            )
            .with_for_update()
        )
        if intent is None:
            return False
        now = await session.scalar(select(func.clock_timestamp()))
        if now is None:
            raise RuntimeError("PostgreSQL did not return the current timestamp.")
        references = await _load_intent_references(session)
        if not _is_cleanup_candidate(intent, references, now, minimum_age):
            return False
        if closes_ready:
            # A leftover incoming link must stay counted once the ready copy is gone.
            await account_for_incoming_staging(
                session, identity.object_key, incoming_size, backend=identity.backend
            )
        if intent.state != StorageWriteIntentState.PURGE_PENDING:
            intent.state = StorageWriteIntentState.PURGE_PENDING
            intent.purge_started_at = func.clock_timestamp()
        if closes_ready:
            await session.flush()
            await lock_staging_accounting(session)
        return True


async def _finish_orphan_intent(
    session_factory: Any,
    identity: CleanupIntentIdentity,
) -> None:
    from backend.app.models.enums import StorageWriteIntentState
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from backend.app.services.staging_quota import lock_staging_accounting
    from sqlalchemy import func, select

    async with session_factory() as session, session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == identity.backend,
                StorageWriteIntent.object_kind == identity.object_kind,
                StorageWriteIntent.object_key == identity.object_key,
            )
            .with_for_update()
        )
        if intent is None or intent.state != StorageWriteIntentState.PURGE_PENDING:
            raise RuntimeError("Orphan cleanup intent changed before finalization.")
        intent.state = StorageWriteIntentState.PURGED
        intent.purged_at = func.clock_timestamp()
        intent.is_orphan_cleanup = False
        if identity.object_kind in (
            StorageWriteIntentObjectKind.STAGING_INCOMING,
            StorageWriteIntentObjectKind.STAGING_READY,
        ):
            await session.flush()
            await lock_staging_accounting(session)


async def _delete_orphan_intent(
    session_factory: Any,
    settings: Any,
    identity: CleanupIntentIdentity,
    minimum_age: timedelta,
) -> bool:
    from backend.app.staging.factory import create_staging_backend
    from backend.app.storage.factory import create_storage_backend_for

    async def before_delete() -> bool:
        return await _transition_orphan_intent(session_factory, identity, minimum_age)

    async def after_delete() -> None:
        await _finish_orphan_intent(session_factory, identity)

    if identity.object_kind in {
        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
    }:
        storage = create_storage_backend_for(identity.backend, settings)
        if identity.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
            return await storage.delete_with_intent(
                identity.object_key,
                before_delete=before_delete,
                after_delete=after_delete,
            )
        return await storage.delete_temporary_with_intent(
            identity.object_key,
            before_delete=before_delete,
            after_delete=after_delete,
        )

    if identity.backend != "local":
        raise RuntimeError("Only local staging objects can be cleaned by this command.")
    staging = create_staging_backend(settings)
    if identity.object_kind == StorageWriteIntentObjectKind.STAGING_INCOMING:
        return await staging.delete_incoming_with_intent(
            identity.object_key,
            before_delete,
            after_delete,
        )
    if identity.object_kind == StorageWriteIntentObjectKind.STAGING_READY:

        async def before_ready_delete() -> bool:
            incoming_size = await staging.incoming_size(identity.object_key)
            return await _transition_orphan_intent(
                session_factory, identity, minimum_age, incoming_size
            )

        return await staging.delete_ready_with_intent(
            identity.object_key,
            before_ready_delete,
            after_delete,
        )
    return False


async def cleanup_orphan_intents(
    session_factory: Any,
    settings: Any,
    *,
    dry_run: bool = True,
    minimum_age: timedelta = timedelta(days=1),
) -> OrphanCleanupResult:
    """Inspect orphan intents or safely delete eligible objects when explicitly enabled."""

    if minimum_age < timedelta(0):
        raise ValueError("Minimum orphan age cannot be negative.")
    if settings.storage_backend != "local":
        raise RuntimeError("Orphan cleanup supports only the local storage backend.")

    inventory = inventory_local_objects(settings.storage_local_path, settings.staging_local_path)
    async with session_factory() as session, session.begin():
        _, _, missing_published, missing_assets, candidates = await _read_database_inventory(
            session,
            inventory,
            minimum_age,
        )

    purged: list[CleanupIntentIdentity] = []
    skipped: list[CleanupIntentIdentity] = []
    failed: list[CleanupIntentIdentity] = []
    if not dry_run:
        for identity in candidates:
            try:
                deleted = await _delete_orphan_intent(
                    session_factory,
                    settings,
                    identity,
                    minimum_age,
                )
            except Exception as error:
                failed.append(identity)
                logger.exception(
                    "Unable to finish orphan storage cleanup",
                    extra={
                        "event": "orphan_storage_cleanup_failed",
                        "backend": identity.backend,
                        "object_kind": identity.object_kind.value,
                        "object_key": identity.object_key,
                        "exception_type": type(error).__name__,
                    },
                )
            else:
                (purged if deleted else skipped).append(identity)

    return OrphanCleanupResult(
        candidates=tuple(candidates),
        purged=tuple(purged),
        skipped=tuple(skipped),
        failed=tuple(failed),
        unclassified_paths=inventory.unclassified_paths,
        missing_published=tuple(missing_published),
        missing_assets=tuple(missing_assets),
    )


def _object_path(settings: Any, item: StoredObject) -> Path:
    if item.object_kind == StorageWriteIntentObjectKind.STAGING_INCOMING:
        return Path(settings.staging_local_path).resolve() / "incoming" / f"{item.object_key}.part"
    if item.object_kind == StorageWriteIntentObjectKind.STAGING_READY:
        return Path(settings.staging_local_path).resolve() / "ready" / item.object_key
    return Path(settings.storage_local_path).resolve() / item.object_key


async def _record_run(
    session_factory: Any,
    settings: Any,
    started_at: datetime,
    counts: ReconciliationCounts,
    report: OrphanCleanupResult,
    *,
    cleanup_applied: bool,
) -> int:
    """Check each apparently missing file again, then save the run and its findings."""

    from backend.app.services.storage_findings import record_reconciliation

    missing = {
        StoredObject(backend, StorageWriteIntentObjectKind(object_kind), key)
        for backend, object_kind, key in report.missing_published
    } | {
        StoredObject(backend, StorageWriteIntentObjectKind.PERSISTENT_STORAGE, key)
        for backend, key in report.missing_assets
    }

    def still_missing() -> list[StoredObject]:
        absent = []
        for item in missing:
            try:
                _object_path(settings, item).lstat()
            except FileNotFoundError:
                absent.append(item)
        return absent

    absent = await run_blocking_to_completion(still_missing)
    async with session_factory() as session:
        return await record_reconciliation(
            session,
            started_at=started_at,
            counts=counts,
            still_missing=absent,
            cleanup_failures=[
                StoredObject(item.backend, item.object_kind, item.object_key)
                for item in report.failed
            ]
            if cleanup_applied
            else None,
        )


async def run_inventory(
    *,
    record_orphans: bool,
    record_run: bool = False,
    cleanup_orphans: bool = False,
    apply_cleanup: bool = False,
    reconcile_sizes: bool = False,
    require_known_sizes: bool = False,
    minimum_age: timedelta = timedelta(days=1),
) -> int:
    from backend.app.core.config import get_settings
    from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
    from backend.app.models.enums import StorageWriteIntentState
    from backend.app.models.storage_write_intent import StorageWriteIntent
    from sqlalchemy import select

    if apply_cleanup and not cleanup_orphans:
        raise ValueError("Applying cleanup requires --cleanup-orphans.")
    settings = get_settings()
    if settings.storage_backend != "local":
        raise RuntimeError("The local inventory command supports only the local storage backend.")

    started_at = datetime.now(UTC)
    inventory = inventory_local_objects(
        settings.storage_local_path,
        settings.staging_local_path,
    )
    recorded_count = 0
    untracked_count = 0
    unknown_size_intents: tuple[CleanupIntentIdentity, ...] = ()

    try:
        async with AsyncSessionFactory() as session:
            async with session.begin():
                intents, untracked, _, _, _ = await _read_database_inventory(
                    session,
                    inventory,
                    minimum_age,
                )
                untracked_count = len(untracked)
                unknown_size_intents = tuple(
                    CleanupIntentIdentity(intent.backend, intent.object_kind, intent.object_key)
                    for intent in intents
                    if intent.object_kind
                    in (
                        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                        StorageWriteIntentObjectKind.STAGING_INCOMING,
                        StorageWriteIntentObjectKind.STAGING_READY,
                    )
                    and intent.state != StorageWriteIntentState.PURGED
                    and intent.size_bytes is None
                )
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
                            file_info = await run_blocking_to_completion(
                                lambda object_path=item.path: object_path.lstat()
                            )
                        except FileNotFoundError:
                            continue
                        if not stat.S_ISREG(file_info.st_mode):
                            continue
                        size_bytes = (
                            file_info.st_size
                            if item.object_kind
                            in (
                                StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                                StorageWriteIntentObjectKind.STAGING_INCOMING,
                                StorageWriteIntentObjectKind.STAGING_READY,
                            )
                            else None
                        )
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
                                        size_bytes=size_bytes,
                                    )
                                )
                                recorded_count += 1

        local_unknown_size_intents = tuple(
            identity for identity in unknown_size_intents if identity.backend == "local"
        )
        nonlocal_unknown_size_count = len(unknown_size_intents) - len(local_unknown_size_intents)
        reconciled_size_count = 0
        unresolved_size_count = 0
        if reconcile_sizes:
            reconciled_size_count, unresolved_size_count = await _reconcile_unknown_intent_sizes(
                AsyncSessionFactory,
                local_unknown_size_intents,
                inventory,
                Path(settings.storage_local_path).resolve(),
                Path(settings.staging_local_path).resolve(),
            )

        cleanup_report = await cleanup_orphan_intents(
            AsyncSessionFactory,
            settings,
            dry_run=not apply_cleanup,
            minimum_age=minimum_age,
        )
        if apply_cleanup:
            inventory = inventory_local_objects(
                settings.storage_local_path,
                settings.staging_local_path,
            )
            async with AsyncSessionFactory() as session, session.begin():
                _, _, missing_published, missing_assets, _ = await _read_database_inventory(
                    session,
                    inventory,
                    minimum_age,
                )
            cleanup_report = replace(
                cleanup_report,
                missing_published=tuple(missing_published),
                missing_assets=tuple(missing_assets),
            )

        if record_run:
            confirmed_missing = await _record_run(
                AsyncSessionFactory,
                settings,
                started_at,
                ReconciliationCounts(
                    recognized_objects=len(inventory.objects),
                    orphans_recorded=recorded_count,
                    orphans_purged=len(cleanup_report.purged),
                    cleanup_failures=len(cleanup_report.failed),
                    unclassified_paths=len(inventory.unclassified_paths),
                ),
                cleanup_report,
                cleanup_applied=apply_cleanup,
            )
            print(f"Run recorded with confirmed missing objects: {confirmed_missing}")

        print(f"Recognized physical objects: {len(inventory.objects)}")
        print(f"Untracked physical objects: {untracked_count}")
        print(f"Storage intents with unknown sizes: {len(unknown_size_intents)}")
        if reconcile_sizes:
            print(f"Storage intent sizes reconciled: {reconciled_size_count}")
            print(f"Storage intent sizes unresolved locally: {unresolved_size_count}")
            print(f"Non-local storage intents not reconciled: {nonlocal_unknown_size_count}")
        elif unknown_size_intents:
            print("No unknown sizes changed; pass --reconcile-sizes to reconcile local objects.")
            if require_known_sizes:
                print(
                    "Known-size requirement failed; reconcile or purge "
                    "unresolved intents before backup."
                )
        if record_orphans:
            print(f"Orphan-cleanup intents recorded: {recorded_count}")
        elif reconcile_sizes:
            print("No orphan-cleanup intents recorded; size reconciliation was requested.")
        elif apply_cleanup:
            print("No orphan-cleanup intents recorded.")
        else:
            print("No database changes made; pass --record-orphans to record untracked objects.")
        print(f"Published intents with no physical object: {len(cleanup_report.missing_published)}")
        print(f"Live file assets with no physical object: {len(cleanup_report.missing_assets)}")
        print(f"Unclassified filesystem paths: {len(inventory.unclassified_paths)}")
        for path in inventory.unclassified_paths:
            print(f"Unclassified: {path}")
        for backend, object_kind, object_key in cleanup_report.missing_published:
            print(f"Missing published object: {backend}/{object_kind}/{object_key}")
        for backend, object_key in cleanup_report.missing_assets:
            print(f"Missing file asset object: {backend}/persistent_storage/{object_key}")

        if cleanup_orphans:
            print(f"Eligible orphan cleanup intents: {len(cleanup_report.candidates)}")
            for identity in cleanup_report.candidates:
                print(
                    "Cleanup candidate: "
                    f"{identity.backend}/{identity.object_kind.value}/{identity.object_key}"
                )
            if apply_cleanup:
                print(f"Orphan intents purged: {len(cleanup_report.purged)}")
                print(f"Cleanup candidates skipped after recheck: {len(cleanup_report.skipped)}")
                print(f"Cleanup failures: {len(cleanup_report.failed)}")
            else:
                print("Dry run only; pass --apply-cleanup to delete listed objects.")
        else:
            print(
                "No storage objects deleted; pass --cleanup-orphans to inspect cleanup candidates."
            )

        return int(
            bool(
                cleanup_report.unclassified_paths
                or cleanup_report.missing_published
                or cleanup_report.missing_assets
                or cleanup_report.failed
                or (reconcile_sizes and (unresolved_size_count or nonlocal_unknown_size_count))
                or (require_known_sizes and unknown_size_intents)
            )
        )
    finally:
        await dispose_database_engine()


async def run_periodic_inventory(
    run_once: Callable[[], Awaitable[int]],
    stop_event: asyncio.Event,
    *,
    interval_seconds: int,
) -> None:
    """Run inventory/cleanup cycles until the worker receives a shutdown signal."""

    if isinstance(interval_seconds, bool) or interval_seconds < 1:
        raise ValueError("Periodic inventory interval must be a positive number of seconds.")

    while not stop_event.is_set():
        try:
            exit_code = await run_once()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.error(
                "Storage reconciliation cycle failed",
                extra={
                    "event": "storage_reconciliation_cycle_failed",
                    "error_code": "storage_reconciliation_cycle_failed",
                    "exception_type": type(error).__name__,
                },
            )
        else:
            if exit_code:
                logger.warning(
                    "Storage reconciliation reported unresolved objects",
                    extra={
                        "event": "storage_reconciliation_cycle_unresolved",
                        "exit_code": exit_code,
                    },
                )

        if stop_event.is_set():
            break
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue


async def _run_periodic_cli(arguments: argparse.Namespace) -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    handled_signals = (signal.SIGINT, signal.SIGTERM)
    registered_signals = []
    for handled_signal in handled_signals:
        try:
            loop.add_signal_handler(handled_signal, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass
        else:
            registered_signals.append(handled_signal)

    async def run_once() -> int:
        return await run_inventory(
            record_orphans=arguments.record_orphans,
            record_run=arguments.record_run,
            cleanup_orphans=arguments.cleanup_orphans,
            apply_cleanup=arguments.apply_cleanup,
            reconcile_sizes=arguments.reconcile_sizes,
            require_known_sizes=arguments.require_known_sizes,
            minimum_age=timedelta(seconds=arguments.minimum_age_seconds),
        )

    try:
        await run_periodic_inventory(
            run_once,
            stop_event,
            interval_seconds=arguments.loop_interval_seconds,
        )
    finally:
        for handled_signal in registered_signals:
            loop.remove_signal_handler(handled_signal)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--record-orphans",
        action="store_true",
        help="Persist recognized but untracked paths as orphan-cleanup intents.",
    )
    parser.add_argument(
        "--record-run",
        action="store_true",
        help="Save this run and its missing files for operators and monitoring.",
    )
    parser.add_argument(
        "--cleanup-orphans",
        action="store_true",
        help="List stale, unreferenced orphan intents (dry-run unless --apply-cleanup is set).",
    )
    parser.add_argument(
        "--apply-cleanup",
        action="store_true",
        help="Delete eligible objects after rechecking references under their object gates.",
    )
    parser.add_argument(
        "--reconcile-sizes",
        action="store_true",
        help=(
            "Fill unknown persistent-object sizes from regular local files "
            "under their object gates."
        ),
    )
    parser.add_argument(
        "--require-known-sizes",
        action="store_true",
        help="Return nonzero if any persistent intent has an unknown byte size.",
    )
    parser.add_argument(
        "--minimum-age-seconds",
        type=int,
        default=86_400,
        help="Minimum intent age for cleanup, defaulting to one day.",
    )
    parser.add_argument(
        "--loop-interval-seconds",
        type=int,
        default=0,
        help="Repeat inventory at this interval; zero runs once and exits.",
    )
    arguments = parser.parse_args()
    if arguments.minimum_age_seconds < 0:
        parser.error("--minimum-age-seconds cannot be negative.")
    if arguments.loop_interval_seconds < 0:
        parser.error("--loop-interval-seconds cannot be negative.")
    if arguments.apply_cleanup and not arguments.cleanup_orphans:
        parser.error("--apply-cleanup requires --cleanup-orphans.")
    if arguments.require_known_sizes and (
        arguments.record_orphans
        or arguments.record_run
        or arguments.cleanup_orphans
        or arguments.apply_cleanup
        or arguments.reconcile_sizes
    ):
        parser.error(
            "--require-known-sizes is read-only and cannot be combined with mutating flags."
        )
    if arguments.loop_interval_seconds > 0:
        asyncio.run(_run_periodic_cli(arguments))
        return

    raise SystemExit(
        asyncio.run(
            run_inventory(
                record_orphans=arguments.record_orphans,
                record_run=arguments.record_run,
                cleanup_orphans=arguments.cleanup_orphans,
                apply_cleanup=arguments.apply_cleanup,
                reconcile_sizes=arguments.reconcile_sizes,
                require_known_sizes=arguments.require_known_sizes,
                minimum_age=timedelta(seconds=arguments.minimum_age_seconds),
            )
        )
    )


if __name__ == "__main__":
    main()
