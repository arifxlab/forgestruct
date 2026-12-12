import asyncio
import threading
from pathlib import Path

import pytest
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import (
    InvalidStorageKeyError,
    LocalStorageBackend,
    StorageBackendError,
    StorageObjectAlreadyExistsError,
    StorageObjectNotFoundError,
)


@pytest.fixture
def storage(tmp_path) -> LocalStorageBackend:
    return LocalStorageBackend(tmp_path / "storage")


@pytest.mark.asyncio
async def test_store_persists_file_contents(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"ForgeStruct storage test")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)

    destination = tmp_path / "storage" / storage_key

    assert destination.is_file()
    assert destination.read_bytes() == b"ForgeStruct storage test"


@pytest.mark.asyncio
async def test_store_creates_storage_root(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("content", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)

    assert (tmp_path / "storage").is_dir()


@pytest.mark.asyncio
async def test_store_rejects_existing_storage_key(storage, tmp_path) -> None:
    first_source = tmp_path / "first.txt"
    first_source.write_bytes(b"original content")

    second_source = tmp_path / "second.txt"
    second_source.write_bytes(b"replacement content")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(first_source, storage_key)

    with pytest.raises(StorageObjectAlreadyExistsError, match="already exists"):
        await storage.store(second_source, storage_key)

    destination = tmp_path / "storage" / storage_key
    assert destination.read_bytes() == b"original content"


@pytest.mark.asyncio
async def test_store_cleans_temporary_file_after_collision(storage, tmp_path) -> None:
    first_source = tmp_path / "first.txt"
    first_source.write_text("first", encoding="utf-8")

    second_source = tmp_path / "second.txt"
    second_source.write_text("second", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(first_source, storage_key)

    with pytest.raises(StorageObjectAlreadyExistsError):
        await storage.store(second_source, storage_key)

    storage_root = tmp_path / "storage"

    assert list(storage_root.iterdir()) == [storage_root / storage_key]


@pytest.mark.asyncio
async def test_exists_returns_true_for_stored_object(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("content", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)

    assert await storage.exists(storage_key) is True


@pytest.mark.asyncio
async def test_exists_returns_false_for_missing_object(storage) -> None:
    storage_key = "12345678-1234-5678-1234-567812345678"

    assert await storage.exists(storage_key) is False


@pytest.mark.asyncio
async def test_delete_removes_stored_object(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("content", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)
    await storage.delete(storage_key)

    assert await storage.exists(storage_key) is False


@pytest.mark.asyncio
async def test_delete_is_idempotent(storage) -> None:
    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.delete(storage_key)
    await storage.delete(storage_key)


@pytest.mark.asyncio
async def test_delete_cleans_deterministic_interrupted_write_temp(storage, tmp_path) -> None:
    storage_key = "12345678-1234-5678-1234-567812345678"
    storage_root = tmp_path / "storage"
    storage_root.mkdir()
    temporary_path = storage_root / f".upload-{storage_key}.tmp"
    temporary_path.write_bytes(b"interrupted write")

    await storage.delete(storage_key)

    assert not temporary_path.exists()


@pytest.mark.asyncio
async def test_closed_intent_callback_prevents_storage_creation(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"must not be published")
    storage_key = "12345678-1234-5678-1234-567812345678"

    async def reject_write() -> None:
        raise RuntimeError("Intent is closed.")

    async def unexpected_completion() -> None:
        pytest.fail("The completion callback must not run when intent validation fails.")

    with pytest.raises(RuntimeError, match="Intent is closed"):
        await storage.store_with_intent(
            source,
            storage_key,
            before_write=reject_write,
            after_write=unexpected_completion,
        )

    assert not (tmp_path / "storage" / storage_key).exists()
    assert not (tmp_path / "storage" / f".upload-{storage_key}.tmp").exists()


@pytest.mark.asyncio
async def test_intent_delete_retry_recovers_after_physical_delete(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"purge retry")
    storage_key = "12345678-1234-5678-1234-567812345678"
    state = "published"
    fail_after_delete = True

    await storage.store(source, storage_key)

    async def before_delete() -> bool:
        nonlocal state
        if state == "purged":
            return False
        state = "purge_pending"
        return True

    async def after_delete() -> None:
        nonlocal fail_after_delete, state
        if fail_after_delete:
            fail_after_delete = False
            raise RuntimeError("Simulated database commit failure.")
        state = "purged"

    with pytest.raises(RuntimeError, match="database commit failure"):
        await storage.delete_with_intent(
            storage_key,
            before_delete=before_delete,
            after_delete=after_delete,
        )
    assert state == "purge_pending"
    assert not await storage.exists(storage_key)

    await storage.delete_with_intent(
        storage_key,
        before_delete=before_delete,
        after_delete=after_delete,
    )
    assert state == "purged"
    assert not await storage.exists(storage_key)

    async def refuse_stale_write() -> None:
        if state == "purged":
            raise RuntimeError("Intent is purged.")

    with pytest.raises(RuntimeError, match="Intent is purged"):
        await storage.store_with_intent(
            source,
            storage_key,
            before_write=refuse_stale_write,
            after_write=unexpected_completion,
        )
    assert not (tmp_path / "storage" / storage_key).exists()


async def unexpected_completion() -> None:
    pytest.fail("The completion callback must not run when intent validation fails.")


@pytest.mark.asyncio
async def test_delete_waits_for_active_store_then_removes_object(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"complete contents")
    storage_key = "12345678-1234-5678-1234-567812345678"
    write_started = threading.Event()
    release_write = threading.Event()
    original_store = storage._store_sync

    def blocked_store(source_path: Path, key: str) -> None:
        write_started.set()
        if not release_write.wait(5):
            raise TimeoutError("Test did not release the storage write.")
        original_store(source_path, key)

    monkeypatch.setattr(storage, "_store_sync", blocked_store)
    writer = asyncio.create_task(storage.store(source, storage_key))

    try:
        assert await asyncio.to_thread(write_started.wait, 5)
        deleter = asyncio.create_task(storage.delete(storage_key))
        await asyncio.sleep(0.05)
        assert not deleter.done()
    finally:
        release_write.set()

    await writer
    await deleter

    assert not await storage.exists(storage_key)
    assert not (tmp_path / "storage" / f".upload-{storage_key}.tmp").exists()


@pytest.mark.asyncio
async def test_cancellation_does_not_release_storage_gate_before_thread_finishes(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"complete contents")
    storage_key = "12345678-1234-5678-1234-567812345678"
    write_started = threading.Event()
    release_write = threading.Event()
    original_store = storage._store_sync

    def blocked_store(source_path: Path, key: str) -> None:
        write_started.set()
        if not release_write.wait(5):
            raise TimeoutError("Test did not release the storage write.")
        original_store(source_path, key)

    monkeypatch.setattr(storage, "_store_sync", blocked_store)
    writer = asyncio.create_task(storage.store(source, storage_key))

    try:
        assert await asyncio.to_thread(write_started.wait, 5)
        writer.cancel()
        await asyncio.sleep(0.05)
        assert not writer.done()
        deleter = asyncio.create_task(storage.delete(storage_key))
        await asyncio.sleep(0.05)
        assert not deleter.done()
    finally:
        release_write.set()

    with pytest.raises(asyncio.CancelledError):
        await writer
    await deleter

    assert not await storage.exists(storage_key)


@pytest.mark.asyncio
async def test_copy_holds_source_gate_until_copy_task_finishes(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"copy contents")
    destination = tmp_path / "destination.txt"
    storage_key = "12345678-1234-5678-1234-567812345678"
    await storage.store(source, storage_key)

    copy_started = threading.Event()
    release_copy = threading.Event()
    original_copy = storage._copy_to_sync

    def blocked_copy(key: str, destination_path: Path) -> None:
        copy_started.set()
        if not release_copy.wait(5):
            raise TimeoutError("Test did not release the storage copy.")
        original_copy(key, destination_path)

    monkeypatch.setattr(storage, "_copy_to_sync", blocked_copy)
    copier = asyncio.create_task(storage.copy_to(storage_key, destination))

    try:
        assert await asyncio.to_thread(copy_started.wait, 5)
        deleter = asyncio.create_task(storage.delete(storage_key))
        await asyncio.sleep(0.05)
        assert not deleter.done()
    finally:
        release_copy.set()

    await copier
    await deleter

    assert destination.read_bytes() == b"copy contents"
    assert not await storage.exists(storage_key)
    assert not list(tmp_path.glob(".forgestruct-copy-*.tmp"))


@pytest.mark.asyncio
async def test_staged_transfer_serializes_both_staging_and_storage_deletion(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    staging = LocalDurableStaging(tmp_path / "staging")
    staging_key = "12345678-1234-5678-1234-567812345678"
    storage_key = "87654321-4321-8765-4321-876543218765"

    async def chunks():
        yield b"coordinated transfer"

    await staging.stage(chunks(), staging_key, 1024)
    write_started = threading.Event()
    release_write = threading.Event()
    original_store = storage._store_sync

    def blocked_store(source_path: Path, key: str) -> None:
        write_started.set()
        if not release_write.wait(5):
            raise TimeoutError("Test did not release the staged transfer.")
        original_store(source_path, key)

    monkeypatch.setattr(storage, "_store_sync", blocked_store)
    transfer = asyncio.create_task(storage.store_from_staging(staging, staging_key, storage_key))

    try:
        assert await asyncio.to_thread(write_started.wait, 5)
        remove_ready = asyncio.create_task(staging.delete_ready(staging_key))
        remove_storage = asyncio.create_task(storage.delete(storage_key))
        await asyncio.sleep(0.05)
        assert not remove_ready.done()
        assert not remove_storage.done()
    finally:
        release_write.set()

    await transfer
    await asyncio.gather(remove_ready, remove_storage)
    assert not (staging._ready / staging_key).exists()
    assert not await storage.exists(storage_key)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "storage_key",
    [
        "../outside.txt",
        "../../etc/passwd",
        "C:\\Windows\\system.ini",
        "/etc/passwd",
        "",
        "not-a-uuid",
        "12345678123456781234567812345678",
    ],
)
async def test_rejects_invalid_storage_keys(storage, storage_key: str) -> None:
    with pytest.raises(InvalidStorageKeyError):
        await storage.exists(storage_key)


@pytest.mark.asyncio
async def test_store_rejects_missing_source(storage, tmp_path) -> None:
    source = tmp_path / "missing.txt"
    storage_key = "12345678-1234-5678-1234-567812345678"

    with pytest.raises(StorageBackendError, match="does not exist"):
        await storage.store(source, storage_key)


@pytest.mark.asyncio
async def test_store_rejects_symlink_source(storage, tmp_path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("content", encoding="utf-8")

    source = tmp_path / "source-link.txt"

    try:
        source.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    storage_key = "12345678-1234-5678-1234-567812345678"

    with pytest.raises(StorageBackendError, match="regular file"):
        await storage.store(source, storage_key)


@pytest.mark.asyncio
async def test_exists_rejects_symlink_object(storage, tmp_path) -> None:
    storage_root = tmp_path / "storage"
    storage_root.mkdir()

    external_file = tmp_path / "external.txt"
    external_file.write_text("outside storage", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    try:
        (storage_root / storage_key).symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StorageBackendError, match="regular file"):
        await storage.exists(storage_key)


@pytest.mark.asyncio
async def test_store_does_not_leave_temporary_files(storage, tmp_path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("content", encoding="utf-8")

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)

    storage_root = tmp_path / "storage"

    assert list(storage_root.iterdir()) == [storage_root / storage_key]


@pytest.mark.asyncio
async def test_store_preserves_published_object_when_temp_cleanup_fails(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"ForgeStruct cleanup failure test")
    storage_key = "12345678-1234-5678-1234-567812345678"
    original_unlink = Path.unlink
    cleanup_attempts = 0

    def fail_first_temporary_cleanup(
        path: Path,
        *,
        missing_ok: bool = False,
    ) -> None:
        nonlocal cleanup_attempts
        if path.name.startswith(".upload-"):
            cleanup_attempts += 1
            if cleanup_attempts == 1:
                raise PermissionError("Simulated temporary cleanup failure.")
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", fail_first_temporary_cleanup)

    await storage.store(source, storage_key)

    storage_root = tmp_path / "storage"
    destination = storage_root / storage_key
    assert destination.is_file()
    assert destination.read_bytes() == b"ForgeStruct cleanup failure test"
    assert await storage.exists(storage_key) is True
    assert cleanup_attempts == 2
    assert list(storage_root.iterdir()) == [destination]


@pytest.mark.asyncio
async def test_store_succeeds_when_temp_cleanup_persistently_fails(
    storage,
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "source.txt"
    source.write_bytes(b"ForgeStruct persistent cleanup failure test")
    storage_key = "87654321-4321-8765-4321-876543218765"
    original_unlink = Path.unlink
    cleanup_attempts = 0

    def fail_temporary_cleanup(
        path: Path,
        *,
        missing_ok: bool = False,
    ) -> None:
        nonlocal cleanup_attempts
        if path.name.startswith(".upload-"):
            cleanup_attempts += 1
            raise PermissionError("Simulated persistent cleanup failure.")
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", fail_temporary_cleanup)

    await storage.store(source, storage_key)

    storage_root = tmp_path / "storage"
    destination = storage_root / storage_key
    temporary_files = [path for path in storage_root.iterdir() if path.name.startswith(".upload-")]

    assert destination.is_file()
    assert destination.read_bytes() == (b"ForgeStruct persistent cleanup failure test")
    assert await storage.exists(storage_key) is True
    assert cleanup_attempts == 2
    assert len(temporary_files) == 1


@pytest.mark.asyncio
async def test_inspect_rejects_missing_object(storage) -> None:
    storage_key = "12345678-1234-5678-1234-567812345678"

    with pytest.raises(StorageObjectNotFoundError, match="does not exist"):
        await storage.inspect(storage_key)


@pytest.mark.asyncio
async def test_inspect_creates_missing_storage_root(storage, tmp_path) -> None:
    storage_key = "12345678-1234-5678-1234-567812345678"
    storage_root = tmp_path / "storage"

    with pytest.raises(StorageObjectNotFoundError, match="does not exist"):
        await storage.inspect(storage_key)

    assert storage_root.is_dir()


@pytest.mark.asyncio
async def test_inspect_rejects_symlink_storage_root(tmp_path) -> None:
    storage_root = tmp_path / "storage"
    storage = LocalStorageBackend(storage_root)
    external_directory = tmp_path / "external"
    external_directory.mkdir()
    storage_key = "12345678-1234-5678-1234-567812345678"

    try:
        storage_root.symlink_to(external_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StorageBackendError, match="real directory"):
        await storage.inspect(storage_key)


@pytest.mark.asyncio
async def test_inspect_detects_modified_object(storage, tmp_path) -> None:
    import hashlib

    source = tmp_path / "source.txt"
    source.write_bytes(b"original content")
    storage_key = "12345678-1234-5678-1234-567812345678"
    await storage.store(source, storage_key)

    destination = tmp_path / "storage" / storage_key
    modified_content = b"modified content"
    destination.write_bytes(modified_content)

    metadata = await storage.inspect(storage_key)

    assert metadata.size_bytes == len(modified_content)
    assert metadata.sha256 == hashlib.sha256(modified_content).hexdigest()


@pytest.mark.asyncio
async def test_inspect_rejects_symlink_object(storage, tmp_path) -> None:
    storage_root = tmp_path / "storage"
    storage_root.mkdir()
    external_file = tmp_path / "external.txt"
    external_file.write_text("outside storage", encoding="utf-8")
    storage_key = "12345678-1234-5678-1234-567812345678"

    try:
        (storage_root / storage_key).symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StorageBackendError, match="regular file"):
        await storage.inspect(storage_key)


@pytest.mark.asyncio
async def test_inspect_returns_actual_size_and_sha256(storage, tmp_path) -> None:
    import hashlib

    source = tmp_path / "source.txt"
    content = b"ForgeStruct storage inspection"
    source.write_bytes(content)

    storage_key = "12345678-1234-5678-1234-567812345678"

    await storage.store(source, storage_key)

    metadata = await storage.inspect(storage_key)

    assert metadata.storage_key == storage_key
    assert metadata.size_bytes == len(content)
    assert metadata.sha256 == hashlib.sha256(content).hexdigest()
