import errno
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core import disk_capacity
from backend.app.core.disk_capacity import (
    InsufficientDiskSpaceError,
    VolumeSpace,
    is_disk_full_error,
    measure_volume,
    require_free_space,
)
from backend.app.models.enums import ProcessingOperationType
from backend.app.services.processing_operation_executor import _classify_failure
from backend.app.services.processing_operation_failure import ProcessingFailureDisposition
from backend.app.staging.exceptions import StagingBackendError
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend, StorageBackendError


@pytest.fixture
def free_bytes(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    space = {"free": 100}
    monkeypatch.setattr(disk_capacity, "measure_volume", lambda _: VolumeSpace(1000, space["free"]))
    return space


def test_measures_the_volume_of_a_path_that_does_not_exist_yet(tmp_path: Path) -> None:
    space = measure_volume(tmp_path / "not" / "created")

    assert 0 < space.free_bytes <= space.total_bytes


def test_a_write_may_use_everything_except_the_reserve(free_bytes: dict[str, int]) -> None:
    require_free_space("/volume", needed_bytes=60, reserve_bytes=40)

    with pytest.raises(InsufficientDiskSpaceError):
        require_free_space("/volume", needed_bytes=61, reserve_bytes=40)


def test_recognizes_a_full_volume_behind_other_errors() -> None:
    try:
        try:
            raise OSError(errno.ENOSPC, "full")
        except OSError:
            raise StorageBackendError("hidden") from None
    except StorageBackendError as error:
        assert is_disk_full_error(error)
    assert is_disk_full_error(InsufficientDiskSpaceError())
    assert is_disk_full_error(OSError(errno.EDQUOT, "over quota"))
    assert not is_disk_full_error(OSError(errno.EACCES, "denied"))
    assert not is_disk_full_error(RuntimeError("other"))


async def test_storage_keeps_the_reserve_and_leaves_no_partial_object(
    tmp_path: Path, free_bytes: dict[str, int]
) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"x" * 61)
    storage = LocalStorageBackend(tmp_path / "storage", min_free_bytes=40)
    key = str(uuid4())

    with pytest.raises(StorageBackendError) as failure:
        await storage.store(source, key)

    assert is_disk_full_error(failure.value)
    assert not await storage.exists(key)
    assert not list((tmp_path / "storage").glob("*.tmp"))

    free_bytes["free"] = 101
    await storage.store(source, key)
    assert await storage.exists(key)


async def test_a_low_volume_still_allows_reads_and_deletes(
    tmp_path: Path, free_bytes: dict[str, int]
) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"content")
    storage = LocalStorageBackend(tmp_path / "storage", min_free_bytes=40)
    key = str(uuid4())
    await storage.store(source, key)

    free_bytes["free"] = 0
    assert (await storage.inspect(key)).size_bytes == 7
    await storage.delete(key)
    assert not await storage.exists(key)


async def test_a_private_copy_keeps_the_temporary_reserve(
    tmp_path: Path, free_bytes: dict[str, int]
) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"x" * 50)
    storage = LocalStorageBackend(tmp_path / "storage", temporary_min_free_bytes=60)
    key = str(uuid4())
    await storage.store(source, key)

    with pytest.raises(StorageBackendError) as failure:
        await storage.copy_to(key, tmp_path / "copy")

    assert is_disk_full_error(failure.value)
    assert not (tmp_path / "copy").exists()


async def test_staging_keeps_the_reserve(tmp_path: Path, free_bytes: dict[str, int]) -> None:
    staging = LocalDurableStaging(tmp_path / "staging", min_free_bytes=101)

    async def content():  # type: ignore[no-untyped-def]
        yield b"content"

    with pytest.raises(StagingBackendError) as failure:
        await staging.stage(content(), str(uuid4()), 100)

    assert is_disk_full_error(failure.value)
    assert not [path for path in (tmp_path / "staging").rglob("*") if path.is_file()]


def test_a_full_volume_schedules_a_retry_with_its_own_code() -> None:
    error = StorageBackendError("Unable to persist the staged file.")
    error.__cause__ = OSError(errno.ENOSPC, "full")

    disposition, code, message = _classify_failure(error, ProcessingOperationType.CSV_EXTRACTION)

    assert disposition is ProcessingFailureDisposition.RETRYABLE
    assert code == "STORAGE_CAPACITY_UNAVAILABLE"
    # The same message stays on an operation that has no attempts left.
    assert message == "The server has too little free storage."
