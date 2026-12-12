import asyncio
import hashlib
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import BinaryIO

import pytest
from backend.app.services import file_staging
from backend.app.services.file_staging import (
    InvalidUploadChunkError,
    UploadTooLargeError,
    stage_upload,
)
from backend.app.storage.local import LocalStorageBackend
from backend.app.storage.types import StoredObjectMetadata


async def make_chunks(*chunks: bytes) -> AsyncIterator[bytes]:
    """Create an asynchronous byte stream for testing."""

    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_stage_upload_calculates_size_and_sha256(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    content = b"ForgeStruct file staging"

    async with stage_upload(
        make_chunks(b"ForgeStruct ", b"file ", b"staging"),
        max_size_bytes=1024,
    ) as staged:
        assert staged.size_bytes == len(content)
        assert staged.sha256 == hashlib.sha256(content).hexdigest()
        assert staged.path.read_bytes() == content
        assert staged.path.exists()

    assert not staged.path.exists()


@pytest.mark.asyncio
async def test_stage_upload_accepts_exact_size_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    async with stage_upload(
        make_chunks(b"1234", b"5678"),
        max_size_bytes=8,
    ) as staged:
        assert staged.size_bytes == 8


@pytest.mark.asyncio
async def test_stage_upload_rejects_size_limit_exceeded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    with pytest.raises(UploadTooLargeError):
        async with stage_upload(
            make_chunks(b"1234", b"56789"),
            max_size_bytes=8,
        ):
            pytest.fail("Oversized upload should not be yielded.")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_stage_upload_cleans_up_when_stream_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    async def failing_stream() -> AsyncIterator[bytes]:
        yield b"partial content"
        raise RuntimeError("Simulated upload failure.")

    with pytest.raises(RuntimeError, match="Simulated upload failure"):
        async with stage_upload(
            failing_stream(),
            max_size_bytes=1024,
        ):
            pytest.fail("Failed streams must not produce staged files.")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_stage_upload_cleans_up_when_consumer_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    with pytest.raises(RuntimeError, match="Registration failed"):
        async with stage_upload(
            make_chunks(b"valid content"),
            max_size_bytes=1024,
        ) as staged:
            assert staged.path.exists()
            raise RuntimeError("Registration failed.")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_temporary_upload_cleanup_waits_for_storage_consumer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    storage = LocalStorageBackend(tmp_path / "storage")
    storage_key = "12345678-1234-5678-1234-567812345678"
    write_started = threading.Event()
    release_write = threading.Event()
    original_store = storage._store_sync
    transfers: list[asyncio.Task[StoredObjectMetadata]] = []

    def blocked_store(source: Path, key: str) -> None:
        write_started.set()
        if not release_write.wait(5):
            raise TimeoutError("Test did not release temporary-source consumption.")
        original_store(source, key)

    monkeypatch.setattr(storage, "_store_sync", blocked_store)

    async def before_write() -> None:
        return None

    async def after_write() -> None:
        return None

    async def consume_then_exit() -> Path:
        async with stage_upload(make_chunks(b"temporary source"), 1024) as staged:
            transfers.append(
                asyncio.create_task(
                    storage.store_with_intent(
                        staged.path,
                        storage_key,
                        before_write=before_write,
                        after_write=after_write,
                    )
                )
            )
            assert await asyncio.to_thread(write_started.wait, 5)
            return staged.path

    consumer = asyncio.create_task(consume_then_exit())
    try:
        await asyncio.sleep(0.05)
        assert not consumer.done()
    finally:
        release_write.set()

    staged_path = await consumer
    await transfers[0]
    assert not staged_path.exists()


@pytest.mark.asyncio
async def test_stage_upload_rejects_non_bytes_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    async def invalid_stream() -> AsyncIterator[bytes]:
        yield "not bytes"  # type: ignore[misc]

    with pytest.raises(InvalidUploadChunkError):
        async with stage_upload(
            invalid_stream(),
            max_size_bytes=1024,
        ):
            pytest.fail("Invalid chunks must be rejected.")

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_stage_upload_rejects_non_positive_limit() -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        async with stage_upload(
            make_chunks(b"content"),
            max_size_bytes=0,
        ):
            pytest.fail("Invalid size limits must be rejected.")


@pytest.mark.asyncio
async def test_stage_upload_supports_empty_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    async with stage_upload(
        make_chunks(b"", b""),
        max_size_bytes=1024,
    ) as staged:
        assert staged.size_bytes == 0
        assert staged.sha256 == hashlib.sha256(b"").hexdigest()
        assert staged.path.read_bytes() == b""

    assert not staged.path.exists()


@pytest.mark.asyncio
async def test_stage_upload_waits_for_inflight_write_after_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    write_started = threading.Event()
    allow_write_to_finish = threading.Event()

    def blocking_write(file_object: BinaryIO, chunk: bytes) -> None:
        write_started.set()

        if not allow_write_to_finish.wait(timeout=5):
            raise TimeoutError("Timed out waiting to finish the staged write.")

        file_object.write(chunk)

    monkeypatch.setattr(file_staging, "_write_chunk", blocking_write)

    task = asyncio.create_task(_consume_staged_upload(make_chunks(b"cancellation test")))

    assert await asyncio.to_thread(write_started.wait, 5), (
        "The staging worker did not start writing."
    )

    task.cancel()
    await asyncio.sleep(0)

    assert not task.done(), "Cancellation must wait for the in-flight write to finish."

    allow_write_to_finish.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_stage_upload_waits_for_inflight_cleanup_after_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    unlink_started = threading.Event()
    allow_unlink_to_finish = threading.Event()
    original_unlink = Path.unlink

    def blocking_unlink(
        path: Path,
        *,
        missing_ok: bool = False,
    ) -> None:
        if path.suffix == ".stage":
            unlink_started.set()

            if not allow_unlink_to_finish.wait(timeout=5):
                raise TimeoutError("Timed out waiting to finish staged cleanup.")

        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", blocking_unlink)

    task = asyncio.create_task(_exit_staging_context())

    assert await asyncio.to_thread(unlink_started.wait, 5), (
        "The staging cleanup worker did not start."
    )

    task.cancel()
    await asyncio.sleep(0)

    assert not task.done(), "Cancellation must wait for the in-flight cleanup operation."

    allow_unlink_to_finish.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert list(tmp_path.iterdir()) == []


async def _consume_staged_upload(chunks: AsyncIterator[bytes]) -> None:
    """Consume a staged upload for cancellation testing."""

    async with stage_upload(chunks, max_size_bytes=1024):
        await asyncio.Future()


async def _exit_staging_context() -> None:
    """Exit a staging context to exercise cancellation during cleanup."""

    async with stage_upload(
        make_chunks(b"cleanup cancellation test"),
        max_size_bytes=1024,
    ):
        pass
