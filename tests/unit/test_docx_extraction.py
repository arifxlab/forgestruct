import asyncio
import sys
from io import BytesIO
from typing import Any
from zipfile import ZipFile

import pytest
from backend.app.core.config import Settings
from backend.app.services import docx_extraction
from backend.app.services.docx_extraction import (
    DocxExtractionResult,
    DocxInputDirectory,
    DocxResourceLimitError,
    InvalidDocxError,
    UnsupportedDocxError,
    extract_docx,
)
from docx import Document


def build_settings(**overrides: Any) -> Settings:
    settings = Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
    )
    return settings.model_copy(update=overrides)


def build_docx(*, with_content: bool = True) -> bytes:
    document = Document()
    document.core_properties.title = "DOCX extraction test"
    document.core_properties.author = "ForgeStruct"
    document.core_properties.subject = "Structured extraction"
    if with_content:
        document.add_heading("Overview", level=1)
        document.add_paragraph("First paragraph.")
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Name"
        table.cell(0, 1).text = "Value"
        table.cell(1, 0).text = "Status"
        table.cell(1, 1).text = "Ready"
        document.add_paragraph("Final paragraph.")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


async def extract_content(
    content: bytes,
    settings: Settings | None = None,
) -> DocxExtractionResult:
    input_directory = DocxInputDirectory()
    path = input_directory.path / "input.docx"
    path.write_bytes(content)
    try:
        return await extract_docx(path, settings, input_directory=input_directory)
    finally:
        input_directory.cleanup_if_caller_owned()


@pytest.mark.asyncio
async def test_extracts_properties_and_ordered_paragraph_heading_and_table_blocks() -> None:
    result = await extract_content(build_docx())

    assert result.properties.title == "DOCX extraction test"
    assert result.properties.author == "ForgeStruct"
    assert result.properties.subject == "Structured extraction"
    assert [(block.sequence_number, block.block_type, block.text) for block in result.blocks] == [
        (0, "heading", "Overview"),
        (1, "paragraph", "First paragraph."),
        (2, "table", ""),
        (3, "paragraph", "Final paragraph."),
    ]
    assert result.blocks[0].style == "Heading 1"
    assert result.blocks[2].table_data == (
        ("Name", "Value"),
        ("Status", "Ready"),
    )


@pytest.mark.asyncio
async def test_empty_docx_is_a_successful_empty_extraction() -> None:
    result = await extract_content(build_docx(with_content=False))

    assert result.properties.title == "DOCX extraction test"
    assert result.blocks == ()


@pytest.mark.asyncio
async def test_rejects_non_docx_zip_and_malformed_package() -> None:
    ordinary_zip = BytesIO()
    with ZipFile(ordinary_zip, "w") as archive:
        archive.writestr("notes.txt", "not an Office document")

    with pytest.raises(UnsupportedDocxError):
        await extract_content(ordinary_zip.getvalue())

    malformed = b"PK\x03\x04" + b"\x00" * 32
    with pytest.raises(InvalidDocxError):
        await extract_content(malformed)


@pytest.mark.asyncio
async def test_enforces_input_archive_output_and_block_limits() -> None:
    content = build_docx()

    with pytest.raises(DocxResourceLimitError, match="input exceeds") as input_error:
        await extract_content(content, build_settings(processing_docx_max_input_bytes=1))
    assert input_error.value.error_code == "DOCX_INPUT_LIMIT_EXCEEDED"

    with pytest.raises(DocxResourceLimitError) as archive_error:
        await extract_content(
            content,
            build_settings(processing_docx_max_archive_entries=1),
        )
    assert archive_error.value.error_code == "DOCX_ARCHIVE_ENTRY_LIMIT_EXCEEDED"

    with pytest.raises(DocxResourceLimitError) as output_error:
        await extract_content(content, build_settings(processing_docx_max_output_bytes=1))
    assert output_error.value.error_code == "DOCX_OUTPUT_LIMIT_EXCEEDED"

    with pytest.raises(DocxResourceLimitError) as block_error:
        await extract_content(content, build_settings(processing_docx_max_blocks=1))
    assert block_error.value.error_code == "DOCX_BLOCK_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_enforces_expanded_archive_and_table_cell_limits() -> None:
    content = build_docx()
    with pytest.raises(DocxResourceLimitError) as archive_error:
        await extract_content(
            content,
            build_settings(processing_docx_max_archive_uncompressed_bytes=1),
        )
    assert archive_error.value.error_code == "DOCX_ARCHIVE_SIZE_LIMIT_EXCEEDED"

    with pytest.raises(DocxResourceLimitError) as cells_error:
        await extract_content(content, build_settings(processing_docx_max_table_cells=1))
    assert cells_error.value.error_code == "DOCX_TABLE_CELL_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_parser_process_does_not_block_loop_and_cleans_input_after_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_directory = DocxInputDirectory()
    path = input_directory.path / "input.docx"
    path.write_bytes(b"parser fixture")
    marker = input_directory.path / "parser-started"
    command = [
        sys.executable,
        "-c",
        "import sys,time; from pathlib import Path; "
        "Path(sys.argv[1]).write_text('started'); time.sleep(30)",
        str(marker),
    ]
    monkeypatch.setattr(
        docx_extraction,
        "build_parser_command",
        lambda *_args, **_kwargs: command,
    )
    loop = asyncio.get_running_loop()
    execution = asyncio.create_task(
        extract_docx(path, build_settings(), input_directory=input_directory)
    )
    for _ in range(100):
        if marker.is_file():
            break
        await asyncio.sleep(0.01)
    assert marker.is_file()
    assert path.is_file()
    assert input_directory.path.is_dir()
    loop_turn = asyncio.Event()
    loop.call_soon(loop_turn.set)
    await asyncio.wait_for(loop_turn.wait(), timeout=0.1)
    execution.cancel()
    with pytest.raises(asyncio.CancelledError):
        await execution

    for _ in range(100):
        if not input_directory.path.exists():
            break
        await asyncio.sleep(0.01)
    assert not input_directory.path.exists()


@pytest.mark.asyncio
async def test_parser_timeout_terminates_child_and_cleans_temporary_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_directory = DocxInputDirectory()
    path = input_directory.path / "input.docx"
    path.write_bytes(b"parser fixture")
    marker = input_directory.path / "parser-started"
    command = [
        sys.executable,
        "-c",
        "import sys,time; from pathlib import Path; "
        "Path(sys.argv[1]).write_text('started'); time.sleep(30)",
        str(marker),
    ]
    monkeypatch.setattr(
        docx_extraction,
        "build_parser_command",
        lambda *_args, **_kwargs: command,
    )
    settings = build_settings(processing_docx_timeout_seconds=0.5)
    execution = asyncio.create_task(extract_docx(path, settings, input_directory=input_directory))
    for _ in range(100):
        if marker.is_file():
            break
        await asyncio.sleep(0.01)
    assert marker.is_file()
    with pytest.raises(DocxResourceLimitError) as timeout_error:
        await execution
    assert timeout_error.value.error_code == "DOCX_PROCESSING_TIMEOUT"

    for _ in range(100):
        if not input_directory.path.exists():
            break
        await asyncio.sleep(0.01)
    assert not input_directory.path.exists()
