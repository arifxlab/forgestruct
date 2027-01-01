"""Writes to a file system that is really full.

FORGESTRUCT_TEST_SMALL_VOLUME names an empty, disposable file system of at most 64 MiB. CI mounts
one, and fails if these tests are skipped.
"""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core.disk_capacity import is_disk_full_error, measure_volume
from backend.app.staging.exceptions import StagingError
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend, StorageError

VOLUME = os.environ.get("FORGESTRUCT_TEST_SMALL_VOLUME")
_MIB = 1024 * 1024

pytestmark = pytest.mark.skipif(VOLUME is None, reason="No small disposable volume is configured.")


@pytest.fixture
def volume() -> Iterator[Path]:
    root = Path(VOLUME or "") / str(uuid4())
    root.mkdir()
    assert measure_volume(root).total_bytes <= 64 * _MIB, "Refusing to fill a large volume."
    yield root
    for path in sorted(root.rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    root.rmdir()


def leave_free(volume: Path, free_bytes: int) -> Path:
    ballast = volume / "ballast"
    with ballast.open("wb") as file:
        while (excess := measure_volume(volume).free_bytes - free_bytes) > 0:
            file.write(b"x" * min(excess, _MIB))
            file.flush()
    return ballast


async def test_stored_object_fails_whole_and_succeeds_after_space_is_freed(
    volume: Path, tmp_path: Path
) -> None:
    source = tmp_path / "source"
    source.write_bytes(os.urandom(2 * _MIB))
    # Without a reserve, the write itself meets the full volume.
    storage = LocalStorageBackend(volume / "storage", min_free_bytes=0)
    kept, key = str(uuid4()), str(uuid4())
    small = tmp_path / "small"
    small.write_bytes(b"already stored")
    await storage.store(small, kept)
    ballast = leave_free(volume, _MIB)
    # The check before the write is not atomic with it, so another writer can win the race.
    storage_after_check = LocalStorageBackend(volume / "storage", min_free_bytes=-(64 * _MIB))

    for backend in (storage, storage_after_check):
        with pytest.raises((OSError, StorageError)) as failure:
            await backend.store(source, key)
        assert is_disk_full_error(failure.value)
        assert not await storage.exists(key)
    assert (await storage.inspect(kept)).size_bytes == len(b"already stored")

    ballast.unlink()
    await storage.store(source, key)
    assert (await storage.inspect(key)).size_bytes == 2 * _MIB


async def test_staged_upload_fails_whole_and_succeeds_after_space_is_freed(volume: Path) -> None:
    staging = LocalDurableStaging(volume / "staging", min_free_bytes=0)
    key = str(uuid4())
    ballast = leave_free(volume, _MIB)

    async def content() -> AsyncIterator[bytes]:
        for _ in range(4):
            yield os.urandom(_MIB)

    with pytest.raises((OSError, StagingError)) as failure:
        await staging.stage(content(), key, 8 * _MIB)
    assert is_disk_full_error(failure.value)

    ballast.unlink()
    assert (await staging.stage(content(), str(uuid4()), 8 * _MIB)).size_bytes == 4 * _MIB
