from pathlib import Path

import pytest
from backend.app.storage.local import (
    InvalidStorageKeyError,
    LocalStorageBackend,
    StorageBackendError,
)

STORAGE_KEY = "12345678-1234-5678-1234-567812345678"


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(tmp_path / "storage")


@pytest.mark.asyncio
async def test_copy_to_copies_stored_object(storage, tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"stored file content")
    await storage.store(source, STORAGE_KEY)

    destination = tmp_path / "document.pdf"
    await storage.copy_to(STORAGE_KEY, destination)

    assert destination.read_bytes() == b"stored file content"
    assert (tmp_path / "storage" / STORAGE_KEY).read_bytes() == b"stored file content"


@pytest.mark.asyncio
async def test_copy_to_does_not_overwrite_destination(storage, tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"stored content")
    await storage.store(source, STORAGE_KEY)

    destination = tmp_path / "document.pdf"
    destination.write_bytes(b"existing content")
    with pytest.raises(StorageBackendError, match="already exists"):
        await storage.copy_to(STORAGE_KEY, destination)

    assert destination.read_bytes() == b"existing content"


@pytest.mark.asyncio
async def test_copy_to_rejects_invalid_storage_key(
    storage,
    tmp_path: Path,
) -> None:
    destination = tmp_path / "document.pdf"

    with pytest.raises(InvalidStorageKeyError):
        await storage.copy_to("../outside.pdf", destination)


@pytest.mark.asyncio
async def test_copy_to_rejects_symlink_storage_object(
    storage,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "storage"
    storage_root.mkdir()
    external_file = tmp_path / "external.pdf"
    external_file.write_bytes(b"outside storage")
    try:
        (storage_root / STORAGE_KEY).symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    destination = tmp_path / "document.pdf"
    with pytest.raises(StorageBackendError, match="regular file"):
        await storage.copy_to(STORAGE_KEY, destination)


@pytest.mark.asyncio
async def test_copy_to_cleans_temporary_file(storage, tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"temporary cleanup verification")
    await storage.store(source, STORAGE_KEY)

    destination = tmp_path / "document.pdf"
    await storage.copy_to(STORAGE_KEY, destination)

    temporary_files = list(tmp_path.glob(".forgestruct-copy-*.tmp"))
    assert destination.read_bytes() == b"temporary cleanup verification"
    assert temporary_files == []


@pytest.mark.asyncio
async def test_copy_to_requires_existing_destination_directory(
    storage,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"content")
    await storage.store(source, STORAGE_KEY)

    destination = tmp_path / "missing" / "document.pdf"
    with pytest.raises(StorageBackendError, match="destination directory"):
        await storage.copy_to(STORAGE_KEY, destination)

    assert not destination.parent.exists()
