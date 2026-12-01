import asyncio
import hashlib
import threading
from collections.abc import AsyncIterable

import pytest
from backend.app.staging.local import LocalDurableStaging

STAGING_KEY = "12345678-1234-5678-1234-567812345678"


async def byte_chunks(*chunks: bytes) -> AsyncIterable[bytes]:
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_cancellation_waits_for_in_flight_write_and_cleans_incoming_file(
    tmp_path,
    monkeypatch,
) -> None:
    staging = LocalDurableStaging(tmp_path / "staging")

    write_started = threading.Event()
    release_write = threading.Event()

    original_write = staging._write_sync

    def blocking_write(descriptor: int, chunk: bytes) -> None:
        write_started.set()

        if not release_write.wait(timeout=10):
            raise TimeoutError("Test did not release the blocked filesystem write.")

        original_write(descriptor, chunk)

    monkeypatch.setattr(staging, "_write_sync", blocking_write)

    task = asyncio.create_task(
        staging.stage(
            byte_chunks(b"durable content"),
            STAGING_KEY,
            1024,
        )
    )

    try:
        assert await asyncio.to_thread(write_started.wait, 5), (
            "Filesystem write did not start within the expected time."
        )

        task.cancel()

        # Cancellation must wait for the running filesystem operation.
        assert not task.done()

    finally:
        release_write.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    incoming_path = tmp_path / "staging" / "incoming" / f"{STAGING_KEY}.part"

    ready_path = tmp_path / "staging" / "ready" / STAGING_KEY

    assert not incoming_path.exists()
    assert not ready_path.exists()


@pytest.mark.asyncio
async def test_cancellation_during_publication_preserves_ready_object(
    tmp_path,
    monkeypatch,
) -> None:
    staging = LocalDurableStaging(tmp_path / "staging")

    publication_started = threading.Event()
    release_publication = threading.Event()
    original_publish = staging._publish_sync

    def blocking_publish(incoming_path, staging_key):
        publication_started.set()

        if not release_publication.wait(timeout=10):
            raise TimeoutError("Test did not release the blocked publication.")

        return original_publish(incoming_path, staging_key)

    monkeypatch.setattr(staging, "_publish_sync", blocking_publish)

    task = asyncio.create_task(
        staging.stage(
            byte_chunks(b"durable content"),
            STAGING_KEY,
            1024,
        )
    )

    try:
        assert await asyncio.to_thread(publication_started.wait, 5), (
            "Publication did not start within the expected time."
        )

        task.cancel()

        assert not task.done()

    finally:
        release_publication.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    incoming_path = tmp_path / "staging" / "incoming" / f"{STAGING_KEY}.part"
    ready_path = tmp_path / "staging" / "ready" / STAGING_KEY

    assert not incoming_path.exists()
    assert ready_path.is_file()

    metadata = await staging.inspect(STAGING_KEY)

    assert metadata.staging_key == STAGING_KEY
    assert metadata.size_bytes == len(b"durable content")
    assert metadata.sha256 == hashlib.sha256(b"durable content").hexdigest()
