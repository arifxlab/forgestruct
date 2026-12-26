from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from backend.app.filesystem_gates import FileSystemGate
from backend.app.models.enums import StorageWriteIntentObjectKind, StorageWriteIntentState
from scripts.storage_write_intent_inventory import (
    CleanupIntentIdentity,
    _IntentReferences,
    _is_cleanup_candidate,
    _reconcile_unknown_intent_sizes,
    inventory_local_objects,
    run_periodic_inventory,
)


def test_inventory_classifies_relational_namespaces_and_temporary_files(
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "storage"
    staging_root = tmp_path / "staging"
    incoming = staging_root / "incoming"
    ready = staging_root / "ready"
    for directory in (storage_root, incoming, ready):
        directory.mkdir(parents=True)

    persistent_key = str(uuid4())
    temporary_key = str(uuid4())
    staging_key = str(uuid4())
    (storage_root / persistent_key).write_bytes(b"persistent")
    (storage_root / f".upload-{temporary_key}.tmp").write_bytes(b"deterministic temporary")
    (storage_root / ".upload-abandoned.tmp").write_bytes(b"temporary")
    (storage_root / ".forgestruct-copy-abc123.tmp").write_bytes(b"copy temporary")
    (incoming / f"{staging_key}.part").write_bytes(b"incoming")
    (ready / staging_key).write_bytes(b"ready")
    (storage_root / "unrecognized.dat").write_bytes(b"unknown")

    inventory = inventory_local_objects(storage_root, staging_root)

    assert {(item.object_kind, item.object_key) for item in inventory.objects} == {
        (StorageWriteIntentObjectKind.PERSISTENT_STORAGE, persistent_key),
        (
            StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
            f".upload-{temporary_key}.tmp",
        ),
        (StorageWriteIntentObjectKind.STORAGE_TEMPORARY, ".upload-abandoned.tmp"),
        (StorageWriteIntentObjectKind.STORAGE_TEMPORARY, ".forgestruct-copy-abc123.tmp"),
        (StorageWriteIntentObjectKind.STAGING_INCOMING, staging_key),
        (StorageWriteIntentObjectKind.STAGING_READY, staging_key),
    }
    assert inventory.unclassified_paths == (storage_root / "unrecognized.dat",)
    persistent_object = next(
        item
        for item in inventory.objects
        if item.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE
    )
    assert persistent_object.size_bytes == len(b"persistent")


@pytest.mark.asyncio
async def test_reconciliation_recovers_known_local_size_and_reports_missing_object(
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "storage"
    staging_root = tmp_path / "staging"
    storage_root.mkdir()
    ready_root = staging_root / "ready"
    ready_root.mkdir(parents=True)
    object_key = str(uuid4())
    object_path = storage_root / object_key
    object_path.write_bytes(b"recoverable bytes")
    staging_key = str(uuid4())
    staging_path = ready_root / staging_key
    staging_path.write_bytes(b"staging recoverable bytes")
    inventory = inventory_local_objects(storage_root, staging_root)
    identity = CleanupIntentIdentity(
        "local",
        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key,
    )
    unknown_intent = SimpleNamespace(
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        state=StorageWriteIntentState.WRITING,
        size_bytes=None,
    )

    class FakeSession:
        def __init__(self, intent: SimpleNamespace) -> None:
            self.intent = intent

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def begin(self) -> FakeSession:
            return self

        async def scalar(self, statement: object) -> SimpleNamespace:
            return self.intent

    reconciled, unresolved = await _reconcile_unknown_intent_sizes(
        lambda: FakeSession(unknown_intent),
        (identity,),
        inventory,
        storage_root,
        staging_root,
    )
    assert reconciled == 1
    assert unresolved == 0
    assert unknown_intent.size_bytes == len(b"recoverable bytes")

    missing_identity = CleanupIntentIdentity(
        "local",
        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        str(uuid4()),
    )
    reconciled, unresolved = await _reconcile_unknown_intent_sizes(
        lambda: FakeSession(),
        (missing_identity,),
        inventory,
        storage_root,
        staging_root,
    )
    assert reconciled == 0
    assert unresolved == 1

    unknown_staging_intent = SimpleNamespace(
        object_kind=StorageWriteIntentObjectKind.STAGING_READY,
        state=StorageWriteIntentState.WRITING,
        size_bytes=None,
    )
    staging_inventory = inventory_local_objects(storage_root, staging_root)
    staging_identity = CleanupIntentIdentity(
        "local",
        StorageWriteIntentObjectKind.STAGING_READY,
        staging_key,
    )
    reconciled, unresolved = await _reconcile_unknown_intent_sizes(
        lambda: FakeSession(unknown_staging_intent),
        (staging_identity,),
        staging_inventory,
        storage_root,
        staging_root,
    )
    assert reconciled == 1
    assert unresolved == 0
    assert unknown_staging_intent.size_bytes == len(b"staging recoverable bytes")


def test_inventory_waits_for_writer_gate_before_classifying_object(tmp_path: Path) -> None:
    storage_root = tmp_path / "storage"
    staging_root = tmp_path / "staging"
    storage_root.mkdir()
    object_key = str(uuid4())
    object_path = storage_root / object_key
    object_path.write_bytes(b"active write")
    gate = FileSystemGate(storage_root, "local-storage-object", object_key)
    lease = gate.acquire()

    with ThreadPoolExecutor(max_workers=1) as executor:
        inventory_future = executor.submit(inventory_local_objects, storage_root, staging_root)
        time.sleep(0.05)
        assert not inventory_future.done()
        lease.release()
        inventory = inventory_future.result(timeout=5)

    assert any(item.object_key == object_key for item in inventory.objects)


def test_inventory_does_not_follow_symlinked_roots(tmp_path: Path) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    linked_root = tmp_path / "linked"
    try:
        linked_root.symlink_to(real_root, target_is_directory=True)
    except OSError:
        return

    try:
        inventory_local_objects(linked_root, tmp_path / "missing-staging")
    except RuntimeError as error:
        assert "not a real directory" in str(error)
    else:
        raise AssertionError("Expected the inventory to reject a symlink root")


def test_inventory_rejects_symlinked_staging_root(tmp_path: Path) -> None:
    real_root = tmp_path / "real-staging"
    real_root.mkdir()
    linked_root = tmp_path / "linked-staging"
    try:
        linked_root.symlink_to(real_root, target_is_directory=True)
    except OSError:
        return

    try:
        inventory_local_objects(tmp_path / "missing-storage", linked_root)
    except RuntimeError as error:
        assert "not a real directory" in str(error)
    else:
        raise AssertionError("Expected the inventory to reject a symlink staging root")


def test_cleanup_candidate_requires_staleness_and_no_durable_references() -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    cutoff_age = timedelta(days=1)
    object_key = str(uuid4())
    stale_intent = SimpleNamespace(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=object_key,
        file_asset_id=None,
        registration_operation_id=None,
        transformation_id=None,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PUBLISHED,
        updated_at=now - cutoff_age - timedelta(seconds=1),
        purge_started_at=None,
    )

    assert _is_cleanup_candidate(stale_intent, _IntentReferences(), now, cutoff_age)

    fresh_intent = SimpleNamespace(**{**vars(stale_intent), "updated_at": now})
    assert not _is_cleanup_candidate(fresh_intent, _IntentReferences(), now, cutoff_age)

    referenced = _IntentReferences(
        asset_locations=frozenset({("local", object_key)}),
    )
    assert not _is_cleanup_candidate(stale_intent, referenced, now, cutoff_age)

    purge_pending = SimpleNamespace(
        **{
            **vars(fresh_intent),
            "state": StorageWriteIntentState.PURGE_PENDING,
            "purge_started_at": now,
        }
    )
    assert _is_cleanup_candidate(purge_pending, _IntentReferences(), now, cutoff_age)

    purged = SimpleNamespace(**{**vars(purge_pending), "state": StorageWriteIntentState.PURGED})
    assert not _is_cleanup_candidate(purged, _IntentReferences(), now, cutoff_age)


def test_completed_registration_staging_is_cleanup_candidate_only_after_retention() -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    cutoff_age = timedelta(days=1)
    operation_id = uuid4()
    stage_intent = SimpleNamespace(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.STAGING_READY,
        object_key=str(uuid4()),
        file_asset_id=uuid4(),
        registration_operation_id=operation_id,
        transformation_id=None,
        is_orphan_cleanup=False,
        state=StorageWriteIntentState.PUBLISHED,
        updated_at=now,
        published_at=now - cutoff_age - timedelta(seconds=1),
        purge_started_at=None,
    )
    completed = _IntentReferences(completed_registration_ids=frozenset({operation_id}))

    assert _is_cleanup_candidate(stage_intent, completed, now, cutoff_age)
    assert not _is_cleanup_candidate(
        SimpleNamespace(**{**vars(stage_intent), "published_at": now}),
        completed,
        now,
        cutoff_age,
    )
    assert not _is_cleanup_candidate(stage_intent, _IntentReferences(), now, cutoff_age)


@pytest.mark.asyncio
async def test_periodic_inventory_retries_failures_and_stops_cleanly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop_event = asyncio.Event()
    attempts = 0

    async def run_once() -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("private database details")
        stop_event.set()
        return 0

    await run_periodic_inventory(run_once, stop_event, interval_seconds=1)

    assert attempts == 2
    assert "private database details" not in caplog.text
    assert caplog.records[0].event == "storage_reconciliation_cycle_failed"
    assert caplog.records[0].exception_type == "RuntimeError"


@pytest.mark.asyncio
async def test_periodic_inventory_rejects_non_positive_interval() -> None:
    with pytest.raises(ValueError, match="positive number"):
        await run_periodic_inventory(
            lambda: asyncio.sleep(0, result=0),
            asyncio.Event(),
            interval_seconds=0,
        )
