import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from backend.app.core.config import get_settings
from backend.app.services import txt_extraction
from backend.app.services.txt_extraction import (
    TxtInputDirectory,
    TxtMalformedError,
    TxtParserAdmissionClosedError,
    TxtParserOverloadedError,
    TxtProcessingInfrastructureError,
    TxtResourceLimitError,
    TxtSourceIntegrityError,
    TxtUnsupportedEncodingError,
    extract_txt,
    shutdown_txt_parser_executions,
    start_txt_parser_executions,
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


def install_blocked_parser_command(
    monkeypatch: pytest.MonkeyPatch,
    started_file: Path,
) -> None:
    child_script = (
        "import time\n"
        "from pathlib import Path\n"
        f"Path({str(started_file)!r}).touch()\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(
        txt_extraction,
        "build_parser_command",
        lambda *_args, **_kwargs: [sys.executable, "-c", child_script],
    )


async def wait_for_path(path: Path) -> None:
    deadline = asyncio.get_running_loop().time() + 5
    while not path.exists() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert path.exists(), f"expected child process did not create {path}"


@pytest.mark.asyncio
async def test_txt_parser_executes_outside_the_service_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser_process_ids: list[int] = []
    extract_sync = txt_extraction._extract_txt_sync

    def record_process_id(*args: object, **kwargs: object):
        parser_process_ids.append(os.getpid())
        return extract_sync(*args, **kwargs)

    monkeypatch.setattr(txt_extraction, "_extract_txt_sync", record_process_id)

    result = await extract_content(b"isolated text")

    assert result.lines == ("isolated text",)
    assert parser_process_ids == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error_code", "message"),
    (
        ("TXT_MEMORY_LIMIT_EXCEEDED", "Text processing exceeded the configured memory limit."),
        ("TXT_RESULT_LIMIT_EXCEEDED", "The TXT parser result exceeded its file-size limit."),
    ),
)
async def test_preserves_os_resource_errors_reported_by_child_process(
    monkeypatch: pytest.MonkeyPatch,
    error_code: str,
    message: str,
) -> None:
    result_payload = json.dumps(
        {"status": "resource_limit", "error_code": error_code, "message": message}
    )
    child_script = (
        "import sys\n"
        "from pathlib import Path\n"
        f"Path(sys.argv[2]).write_text({result_payload!r}, encoding='utf-8')\n"
    )

    def build_result_command(
        _module_path: str,
        _entrypoint: str,
        arguments: list[str],
    ) -> list[str]:
        return [sys.executable, "-c", child_script, *arguments]

    monkeypatch.setattr(txt_extraction, "build_parser_command", build_result_command)

    with pytest.raises(TxtResourceLimitError) as error:
        await extract_content(b"resource limited")

    assert error.value.error_code == error_code
    assert str(error.value) == message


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
async def test_cancelled_parser_terminates_child_before_releasing_temporary_input(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    started_file = tmp_path / "parser-started"
    install_blocked_parser_command(monkeypatch, started_file)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    task = asyncio.create_task(extract_txt(path, input_directory=input_directory))
    await wait_for_path(started_file)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    deadline = asyncio.get_running_loop().time() + 5
    while input_directory.path.exists() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert not input_directory.path.exists()


@pytest.mark.asyncio
async def test_parser_timeout_kills_and_reaps_child_before_releasing_temporary_input(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    started_file = tmp_path / "parser-started"
    install_blocked_parser_command(monkeypatch, started_file)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    settings = get_settings().model_copy(update={"processing_txt_timeout_seconds": 2.0})
    task = asyncio.create_task(extract_txt(path, settings, input_directory=input_directory))

    await wait_for_path(started_file)
    with pytest.raises(TxtResourceLimitError) as error:
        await task
    assert error.value.error_code == "TXT_PROCESSING_TIMEOUT"
    assert not input_directory.path.exists()


@pytest.mark.asyncio
async def test_failed_ownership_transfer_does_not_clean_up_an_active_parser_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    started_file = tmp_path / "parser-started"
    install_blocked_parser_command(monkeypatch, started_file)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    task = asyncio.create_task(extract_txt(path, input_directory=input_directory))
    await wait_for_path(started_file)

    with pytest.raises(RuntimeError, match="ownership has already transferred"):
        await extract_txt(path, input_directory=input_directory)
    assert path.exists()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    deadline = asyncio.get_running_loop().time() + 5
    while input_directory.path.exists() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert not path.exists()


@pytest.mark.asyncio
async def test_shutdown_cancels_active_child_and_closes_admission(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    start_txt_parser_executions()
    started_file = tmp_path / "parser-started"
    install_blocked_parser_command(monkeypatch, started_file)
    input_directory = TxtInputDirectory()
    path = input_directory.path / "input.txt"
    path.write_text("content", encoding="utf-8")
    task = asyncio.create_task(extract_txt(path, input_directory=input_directory))
    try:
        await wait_for_path(started_file)
        assert await shutdown_txt_parser_executions(5) == 0
        with pytest.raises(
            TxtProcessingInfrastructureError, match="stopped during worker shutdown"
        ):
            await task
        assert not input_directory.path.exists()
        with pytest.raises(TxtParserAdmissionClosedError):
            await extract_content(b"admission is closed")
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        start_txt_parser_executions()
