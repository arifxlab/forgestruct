import asyncio
import hashlib
import os
import tempfile
from collections.abc import AsyncIterable, AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from backend.app.filesystem_gates import FileSystemGate, hold_filesystem_gate


class FileStagingError(Exception):
    """Base exception for temporary file staging failures."""


class UploadTooLargeError(FileStagingError):
    """Raised when an upload exceeds its configured size limit."""


class InvalidUploadChunkError(FileStagingError):
    """Raised when the incoming stream contains invalid data."""


@dataclass(frozen=True, slots=True)
class StagedFile:
    """Metadata describing a completely staged upload."""

    path: Path
    size_bytes: int
    sha256: str


def _flush_and_close(file_object: BinaryIO) -> None:
    """Flush, synchronize, and close a staged file."""

    try:
        file_object.flush()
        os.fsync(file_object.fileno())
    finally:
        file_object.close()


async def _run_blocking[ResultT](
    function: Callable[..., ResultT],
    *args: object,
    **kwargs: object,
) -> ResultT:
    """Run a blocking operation without abandoning its worker on cancellation."""

    operation = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    cancellation_requested = False

    while not operation.done():
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError:
            cancellation_requested = True

    result = operation.result()

    if cancellation_requested:
        raise asyncio.CancelledError

    return result


def _write_chunk(file_object: BinaryIO, chunk: bytes) -> None:
    """Write one upload chunk to the staged file."""

    file_object.write(chunk)


@asynccontextmanager
async def stage_upload(
    chunks: AsyncIterable[bytes],
    max_size_bytes: int,
) -> AsyncIterator[StagedFile]:
    """Stage an asynchronous upload with bounded size and SHA-256 hashing.

    The temporary file is removed when the context exits, including when
    processing, cancellation, or downstream registration fails.
    """

    if max_size_bytes <= 0:
        raise ValueError("Maximum upload size must be greater than zero.")

    temporary_path = Path(tempfile.gettempdir()) / f"forgestruct-{uuid4()}.stage"
    temporary_gate = FileSystemGate(
        temporary_path.parent,
        "local-upload-temporary-source",
        str(temporary_path.resolve()),
    )
    output_file: BinaryIO | None = None
    descriptor = -1

    try:
        async with hold_filesystem_gate(temporary_gate):
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
            descriptor = os.open(temporary_path, flags, 0o600)
            output_file = os.fdopen(descriptor, "wb")
            descriptor = -1

            digest = hashlib.sha256()
            total_bytes = 0

            async for chunk in chunks:
                if not isinstance(chunk, bytes):
                    raise InvalidUploadChunkError("Upload streams must contain bytes.")

                if not chunk:
                    continue

                next_total = total_bytes + len(chunk)

                if next_total > max_size_bytes:
                    raise UploadTooLargeError("Upload exceeds the configured maximum size.")

                await _run_blocking(_write_chunk, output_file, chunk)

                digest.update(chunk)
                total_bytes = next_total

            await _run_blocking(_flush_and_close, output_file)
            output_file = None

        yield StagedFile(
            path=temporary_path,
            size_bytes=total_bytes,
            sha256=digest.hexdigest(),
        )

    finally:
        async with hold_filesystem_gate(temporary_gate):
            try:
                if output_file is not None:
                    await _run_blocking(_flush_and_close, output_file)
            finally:
                try:
                    if descriptor >= 0:
                        await _run_blocking(os.close, descriptor)
                finally:
                    await _run_blocking(
                        temporary_path.unlink,
                        missing_ok=True,
                    )
