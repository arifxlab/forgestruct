import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.services.file_registration import (
    InvalidFileMetadataError,
    _compensate_storage_write,
    _store_without_abandoning,
    _validate_metadata,
)


class BlockingStorage:
    """Storage fake that allows deterministic cancellation testing."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.allow_completion = asyncio.Event()
        self.finished = asyncio.Event()

    async def store(self, source: Path, storage_key: str) -> None:
        self.started.set()
        await self.allow_completion.wait()
        self.finished.set()

    async def delete(self, storage_key: str) -> None:
        self.started.set()
        await self.allow_completion.wait()
        self.finished.set()

    async def exists(self, storage_key: str) -> bool:
        return False


def test_validate_metadata_accepts_valid_metadata() -> None:
    result = _validate_metadata(
        "report.pdf",
        "application/pdf",
        "local",
    )

    assert result == (
        "report.pdf",
        ".pdf",
        "application/pdf",
        "local",
    )


def test_validate_metadata_normalizes_windows_path() -> None:
    result = _validate_metadata(
        r"C:\uploads\documents\report.PDF",
        " application/pdf ",
        " local ",
    )

    assert result == (
        "report.PDF",
        ".pdf",
        "application/pdf",
        "local",
    )


def test_validate_metadata_normalizes_unix_path() -> None:
    result = _validate_metadata(
        "/uploads/documents/report.pdf",
        None,
        "local",
    )

    assert result == ("report.pdf", ".pdf", None, "local")


def test_validate_metadata_accepts_extensionless_filename() -> None:
    result = _validate_metadata(
        "README",
        None,
        "local",
    )

    assert result == ("README", None, None, "local")


def test_validate_metadata_rejects_non_string_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata(  # type: ignore[arg-type]
            123,
            None,
            "local",
        )


def test_validate_metadata_rejects_empty_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("", None, "local")


def test_validate_metadata_rejects_whitespace_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("   ", None, "local")


def test_validate_metadata_rejects_dot_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata(".", None, "local")


def test_validate_metadata_rejects_parent_directory_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("..", None, "local")


def test_validate_metadata_rejects_null_byte_filename() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("report\x00.pdf", None, "local")


def test_validate_metadata_rejects_filename_over_255_characters() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("a" * 252 + ".pdf", None, "local")


def test_validate_metadata_rejects_extension_over_32_characters() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("report." + "a" * 33, None, "local")


def test_validate_metadata_rejects_non_string_media_type() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata(  # type: ignore[arg-type]
            "report.pdf",
            123,
            "local",
        )


def test_validate_metadata_normalizes_blank_media_type_to_none() -> None:
    result = _validate_metadata("report.pdf", "   ", "local")

    assert result == ("report.pdf", ".pdf", None, "local")


def test_validate_metadata_rejects_media_type_over_150_characters() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("report.pdf", "a" * 151, "local")


def test_validate_metadata_rejects_non_string_storage_backend() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata(  # type: ignore[arg-type]
            "report.pdf",
            None,
            123,
        )


def test_validate_metadata_rejects_empty_storage_backend() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("report.pdf", None, "   ")


def test_validate_metadata_rejects_storage_backend_over_30_characters() -> None:
    with pytest.raises(InvalidFileMetadataError):
        _validate_metadata("report.pdf", None, "a" * 31)


@pytest.mark.asyncio
async def test_store_without_abandoning_waits_for_storage_after_cancellation() -> None:
    storage = BlockingStorage()
    task = asyncio.create_task(
        _store_without_abandoning(
            storage,
            Path("staged-upload.pdf"),
            str(uuid4()),
        )
    )

    await asyncio.wait_for(storage.started.wait(), timeout=5)

    task.cancel()
    storage.allow_completion.set()

    cancellation_requested = await asyncio.wait_for(task, timeout=5)

    assert cancellation_requested is True
    assert storage.finished.is_set()


@pytest.mark.asyncio
async def test_compensation_finishes_deletion_after_cancellation() -> None:
    storage = BlockingStorage()
    task = asyncio.create_task(
        _compensate_storage_write(
            storage,
            str(uuid4()),
            uuid4(),
        )
    )

    await asyncio.wait_for(storage.started.wait(), timeout=5)

    task.cancel()
    storage.allow_completion.set()

    await asyncio.wait_for(task, timeout=5)

    assert storage.finished.is_set()
