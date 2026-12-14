import asyncio
import threading
from pathlib import Path

import pytest
from backend.app.core.config import get_settings
from backend.app.services import txt_extraction
from backend.app.services.txt_extraction import (
    TxtInputDirectory,
    TxtMalformedError,
    TxtParserOverloadedError,
    TxtResourceLimitError,
    TxtSourceIntegrityError,
    TxtUnsupportedEncodingError,
    extract_txt,
)


async def extract_content(content: bytes, **setting_updates: object):
    settings = get_settings().model_copy(update=setting_updates)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_bytes(content)
    try:
        return await extract_txt(path, settings, input_directory=input_directory)
    finally:
        input_directory.cleanup_if_caller_owned()


@pytest.mark.asyncio
async def test_extracts_utf8_lines_preserving_blank_lines_and_provenance_fields() -> None:
    result = await extract_content(b"\xef\xbb\xbfAlpha\r\n\r\nOmega\n")

    assert result.encoding == "utf-8-sig"
    assert result.lines == ("Alpha", "", "Omega")
    assert result.line_count == 3
    assert result.character_count == len("Alpha\r\n\r\nOmega\n")


@pytest.mark.asyncio
async def test_extracts_utf16_and_accepts_empty_text() -> None:
    utf16 = await extract_content(b"\xfe\xff" + "First\nSecond".encode("utf-16-be"))
    empty = await extract_content(b"")

    assert utf16.encoding == "utf-16"
    assert utf16.lines == ("First", "Second")
    assert empty.lines == ()
    assert empty.line_count == empty.character_count == 0


@pytest.mark.asyncio
async def test_rejects_unsupported_encoding_and_binary_controls() -> None:
    with pytest.raises(TxtUnsupportedEncodingError):
        await extract_content(b"\xff\xfe\x00\xd8")
    with pytest.raises(TxtMalformedError):
        await extract_content(b"text\x00binary")
    with pytest.raises(TxtMalformedError):
        await extract_content(b"text\x01binary")


@pytest.mark.asyncio
async def test_enforces_input_output_and_line_limits() -> None:
    with pytest.raises(TxtResourceLimitError, match="size limit"):
        await extract_content(b"longer than configured", processing_txt_max_input_bytes=4)
    with pytest.raises(TxtResourceLimitError, match="more lines"):
        await extract_content(b"one\ntwo", processing_txt_max_lines=1)
    with pytest.raises(TxtResourceLimitError, match="output limit"):
        await extract_content(b"long", processing_txt_max_output_bytes=3)


@pytest.mark.asyncio
async def test_rejects_source_copy_with_mismatched_registered_checksum() -> None:
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("source", encoding="utf-8")
    try:
        with pytest.raises(TxtSourceIntegrityError):
            await extract_txt(
                path,
                input_directory=input_directory,
                expected_size_bytes=6,
                expected_sha256="0" * 64,
            )
    finally:
        input_directory.cleanup_if_caller_owned()


@pytest.mark.asyncio
async def test_rejects_extraction_when_parser_capacity_is_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FullAdmission:
        def acquire(self, *, blocking: bool) -> bool:
            assert blocking is False
            return False

    monkeypatch.setattr(txt_extraction, "_TXT_PARSER_ADMISSION", FullAdmission())
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")

    with pytest.raises(TxtParserOverloadedError):
        await extract_txt(path, input_directory=input_directory)
    input_directory.cleanup_if_caller_owned()


@pytest.mark.asyncio
async def test_cancelled_parser_retains_temporary_input_until_thread_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser_started = threading.Event()
    release_parser = threading.Event()

    def blocked_parser(
        path: Path,
        _settings: object,
        _expected_size_bytes: int | None,
        _expected_sha256: str | None,
    ):
        parser_started.set()
        release_parser.wait(timeout=2)
        return txt_extraction.TxtExtractionResult("utf-8", 1, 7, ("content",))

    monkeypatch.setattr(txt_extraction, "_extract_txt_sync", blocked_parser)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    task = asyncio.create_task(extract_txt(path, input_directory=input_directory))
    assert await asyncio.to_thread(parser_started.wait, 2)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert path.exists()

    release_parser.set()
    for _ in range(100):
        if not path.exists():
            break
        await asyncio.sleep(0.01)
    assert not path.exists()


@pytest.mark.asyncio
async def test_parser_timeout_retains_temporary_input_until_thread_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser_started = threading.Event()
    release_parser = threading.Event()

    def blocked_parser(
        path: Path,
        _settings: object,
        _expected_size_bytes: int | None,
        _expected_sha256: str | None,
    ):
        parser_started.set()
        release_parser.wait(timeout=2)
        return txt_extraction.TxtExtractionResult("utf-8", 1, 7, ("content",))

    monkeypatch.setattr(txt_extraction, "_extract_txt_sync", blocked_parser)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    settings = get_settings().model_copy(update={"processing_txt_timeout_seconds": 0.05})
    task = asyncio.create_task(extract_txt(path, settings, input_directory=input_directory))

    try:
        assert await asyncio.to_thread(parser_started.wait, 2)
        with pytest.raises(TxtResourceLimitError) as error:
            await task
        assert error.value.error_code == "TXT_PROCESSING_TIMEOUT"
        assert path.exists()
    finally:
        release_parser.set()
    for _ in range(100):
        if not path.exists():
            break
        await asyncio.sleep(0.01)
    assert not path.exists()


@pytest.mark.asyncio
async def test_failed_ownership_transfer_does_not_clean_up_an_active_parser_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser_started = threading.Event()
    release_parser = threading.Event()

    def blocked_parser(
        path: Path,
        _settings: object,
        _expected_size_bytes: int | None,
        _expected_sha256: str | None,
    ):
        parser_started.set()
        release_parser.wait(timeout=2)
        return txt_extraction.TxtExtractionResult("utf-8", 1, 7, ("content",))

    monkeypatch.setattr(txt_extraction, "_extract_txt_sync", blocked_parser)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    task = asyncio.create_task(extract_txt(path, input_directory=input_directory))
    assert await asyncio.to_thread(parser_started.wait, 2)

    with pytest.raises(RuntimeError, match="ownership has already transferred"):
        await extract_txt(path, input_directory=input_directory)
    assert path.exists()

    release_parser.set()
    await task
    assert not path.exists()
