from pathlib import Path

import pytest
from backend.app.storage.local import (
    InvalidStorageKeyError,
    LocalStorageBackend,
    StorageBackendError,
    StorageObjectAlreadyExistsError,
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
