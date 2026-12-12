import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from backend.app.filesystem_gates import FileSystemGate
from backend.app.models.enums import StorageWriteIntentObjectKind
from scripts.storage_write_intent_inventory import inventory_local_objects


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
