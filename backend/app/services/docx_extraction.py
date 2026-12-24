import asyncio
import json
import os
import re
import signal
import stat
import sys
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from backend.app.core.config import Settings, get_settings
from backend.app.services.parser_process import (
    ParserProcessCancelled,
    ParserProcessError,
    ParserProcessTimeout,
    build_parser_command,
    read_parser_result,
    run_parser_process,
    write_parser_result,
)
from backend.app.services.parser_sandbox import (
    ParserSandboxError,
    apply_office_parser_sandbox,
    prevent_parent_process_inspection,
)

_DOCX_PARSER_MAX_CONCURRENT = 2
_DOCX_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_DOCX_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-docx-parser",
)
_DOCX_PARSER_ADMISSION = threading.BoundedSemaphore(_DOCX_PARSER_MAX_CONCURRENT)
_DOCX_PARSER_STATE_LOCK = threading.Lock()
_DOCX_PARSER_ACTIVE: dict[Future[Any], threading.Event] = {}
_DOCX_PARSER_ACCEPTING = True
_MAX_CONTENT_TYPES_BYTES = 1024 * 1024
_DOCX_MAIN_PART_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)


class DocxExtractionError(Exception):
    """Base exception for DOCX extraction failures."""


class UnsupportedDocxError(DocxExtractionError):
    """Raised when input is not a supported DOCX package."""


class InvalidDocxError(DocxExtractionError):
    """Raised when a DOCX package cannot be parsed."""


class DocxResourceLimitError(DocxExtractionError):
    """Raised when a configured DOCX processing limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class DocxParserOverloadedError(DocxExtractionError):
    """Raised when all bounded DOCX parser slots are in use."""


class DocxParserAdmissionClosedError(DocxExtractionError):
    """Raised when DOCX parser admission is closed for worker shutdown."""


class DocxProcessingInfrastructureError(DocxExtractionError):
    """Raised when isolated DOCX parsing cannot start, finish, or clean up safely."""


@dataclass(frozen=True, slots=True)
class DocxCoreProperties:
    title: str | None
    subject: str | None
    author: str | None
    keywords: str | None
    comments: str | None
    category: str | None
    content_status: str | None
    identifier: str | None
    language: str | None
    last_modified_by: str | None
    last_printed: str | None
    created: str | None
    modified: str | None
    revision: int | None
    version: str | None


@dataclass(frozen=True, slots=True)
class DocxExtractionBlock:
    sequence_number: int
    block_type: str
    style: str | None
    text: str
    table_data: tuple[tuple[str, ...], ...] | None = None


@dataclass(frozen=True, slots=True)
class DocxExtractionResult:
    properties: DocxCoreProperties
    blocks: tuple[DocxExtractionBlock, ...]


class DocxInputDirectory:
    """Temporary DOCX input whose cleanup transfers to an admitted parser thread."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory(prefix="forgestruct-docx-input-")
        self.path = Path(self._directory.name)
        self._lock = threading.Lock()
        self._owner = "caller"

    def transfer_to_parser(self) -> None:
        with self._lock:
            if self._owner != "caller":
                raise RuntimeError("DOCX input directory ownership has already transferred.")
            self._owner = "parser"

    def cleanup_if_caller_owned(self) -> None:
        with self._lock:
            if self._owner != "caller":
                return
            self._owner = "cleaned"
        self._directory.cleanup()

    def cleanup_after_parser(self) -> None:
        with self._lock:
            if self._owner != "parser":
                return
            self._owner = "cleaned"
        self._directory.cleanup()


def _validate_archive(
    path: Path,
    *,
    max_archive_entries: int,
    max_archive_uncompressed_bytes: int,
) -> None:
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > max_archive_entries:
                raise DocxResourceLimitError(
                    "DOCX_ARCHIVE_ENTRY_LIMIT_EXCEEDED",
                    "DOCX archive contains too many entries.",
                )
            if len({entry.filename for entry in entries}) != len(entries):
                raise InvalidDocxError("DOCX archive contains duplicate package entries.")
            if sum(entry.file_size for entry in entries) > max_archive_uncompressed_bytes:
                raise DocxResourceLimitError(
                    "DOCX_ARCHIVE_SIZE_LIMIT_EXCEEDED",
                    "DOCX archive expands beyond the configured size limit.",
                )

            names = {entry.filename for entry in entries}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise UnsupportedDocxError("The archive is not a DOCX document package.")

            content_types_info = archive.getinfo("[Content_Types].xml")
            if content_types_info.file_size > _MAX_CONTENT_TYPES_BYTES:
                raise DocxResourceLimitError(
                    "DOCX_CONTENT_TYPES_LIMIT_EXCEEDED",
                    "DOCX package content types exceed the configured inspection limit.",
                )
            try:
                content_types = ElementTree.fromstring(archive.read(content_types_info))
            except ElementTree.ParseError as exc:
                raise InvalidDocxError("DOCX package content types are malformed.") from exc

            if not any(
                element.attrib.get("PartName") == "/word/document.xml"
                and element.attrib.get("ContentType") == _DOCX_MAIN_PART_CONTENT_TYPE
                for element in content_types
            ):
                raise UnsupportedDocxError("The archive is not a supported DOCX document package.")

            if any(entry.flag_bits & 0x1 for entry in entries):
                raise UnsupportedDocxError("Encrypted DOCX package entries are not supported.")
    except (BadZipFile, OSError, KeyError) as exc:
        raise InvalidDocxError("The DOCX archive is malformed or unreadable.") from exc


def _property_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    text = str(value)
    return text if text else None


def _extract_docx_sync(
    path: Path,
    *,
    max_input_bytes: int,
    max_archive_entries: int,
    max_archive_uncompressed_bytes: int,
    max_output_bytes: int,
    max_blocks: int,
    max_table_cells: int,
) -> DocxExtractionResult:
    try:
        file_stat = path.lstat()
    except OSError as exc:
        raise InvalidDocxError("The DOCX source cannot be inspected.") from exc

    if not stat.S_ISREG(file_stat.st_mode):
        raise InvalidDocxError("The DOCX source must be a regular file.")
    if file_stat.st_size > max_input_bytes:
        raise DocxResourceLimitError(
            "DOCX_INPUT_LIMIT_EXCEEDED",
            "DOCX input exceeds the configured size limit.",
        )

    _validate_archive(
        path,
        max_archive_entries=max_archive_entries,
        max_archive_uncompressed_bytes=max_archive_uncompressed_bytes,
    )

    try:
        document = Document(str(path))
    except Exception as exc:
        raise InvalidDocxError("The DOCX document structure could not be parsed.") from exc

    raw_properties = document.core_properties
    property_values = {
        name: _property_text(getattr(raw_properties, name))
        for name in (
            "title",
            "subject",
            "author",
            "keywords",
            "comments",
            "category",
            "content_status",
            "identifier",
            "language",
            "last_modified_by",
            "last_printed",
            "created",
            "modified",
            "version",
        )
    }
    try:
        revision = raw_properties.revision
    except (AttributeError, ValueError):
        revision = None
    if not isinstance(revision, int):
        revision = None
    properties = DocxCoreProperties(**property_values, revision=revision)

    output_bytes = sum(
        len(value.encode("utf-8")) for value in property_values.values() if value is not None
    )
    if revision is not None:
        output_bytes += len(str(revision).encode("utf-8"))

    def account_output(value: str) -> None:
        nonlocal output_bytes
        output_bytes += len(value.encode("utf-8"))
        if output_bytes > max_output_bytes:
            raise DocxResourceLimitError(
                "DOCX_OUTPUT_LIMIT_EXCEEDED",
                "DOCX extracted output exceeds the configured size limit.",
            )

    if output_bytes > max_output_bytes:
        raise DocxResourceLimitError(
            "DOCX_OUTPUT_LIMIT_EXCEEDED",
            "DOCX extracted output exceeds the configured size limit.",
        )

    blocks: list[DocxExtractionBlock] = []
    table_cell_count = 0
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            paragraph_style = paragraph.style
            style = paragraph_style.name if paragraph_style is not None else None
            text = paragraph.text
            if style:
                account_output(style)
            account_output(text)
            is_heading = bool(style and style.casefold().startswith("heading")) or (
                paragraph_style is not None
                and paragraph_style.style_id.casefold().startswith("heading")
            )
            block_type = "heading" if is_heading else "paragraph"
            blocks.append(
                DocxExtractionBlock(
                    sequence_number=len(blocks),
                    block_type=block_type,
                    style=style,
                    text=text,
                )
            )
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows: list[tuple[str, ...]] = []
            for row in table.rows:
                cells: list[str] = []
                for cell in row.cells:
                    table_cell_count += 1
                    if table_cell_count > max_table_cells:
                        raise DocxResourceLimitError(
                            "DOCX_TABLE_CELL_LIMIT_EXCEEDED",
                            "DOCX document contains more table cells than the configured limit.",
                        )
                    cell_text = cell.text
                    account_output(cell_text)
                    cells.append(cell_text)
                rows.append(tuple(cells))
            blocks.append(
                DocxExtractionBlock(
                    sequence_number=len(blocks),
                    block_type="table",
                    style=None,
                    text="",
                    table_data=tuple(rows),
                )
            )

        if len(blocks) > max_blocks:
            raise DocxResourceLimitError(
                "DOCX_BLOCK_LIMIT_EXCEEDED",
                "DOCX document contains more blocks than the configured limit.",
            )

    return DocxExtractionResult(properties=properties, blocks=tuple(blocks))


def _bridge_parser_future(
    future: Future[DocxExtractionResult],
) -> asyncio.Future[DocxExtractionResult]:
    loop = asyncio.get_running_loop()
    wrapped_future: asyncio.Future[DocxExtractionResult] = loop.create_future()

    def consume_result(completed: asyncio.Future[DocxExtractionResult]) -> None:
        if not completed.cancelled():
            completed.exception()

    def transfer_result(completed: Future[DocxExtractionResult]) -> None:
        def deliver_result() -> None:
            if wrapped_future.done():
                return
            try:
                result = completed.result()
            except BaseException as exc:
                wrapped_future.set_exception(exc)
            else:
                wrapped_future.set_result(result)

        try:
            loop.call_soon_threadsafe(deliver_result)
        except RuntimeError:
            with suppress(BaseException):
                completed.exception()

    wrapped_future.add_done_callback(consume_result)
    future.add_done_callback(transfer_result)
    return wrapped_future


def _docx_result_from_payload(
    result: Any,
    *,
    max_blocks: int,
    max_table_cells: int,
    max_output_bytes: int,
) -> DocxExtractionResult:
    if not isinstance(result, dict) or set(result) != {"properties", "blocks"}:
        raise ValueError("Invalid DOCX result fields.")
    properties = result["properties"]
    property_fields = set(DocxCoreProperties.__dataclass_fields__)
    if not isinstance(properties, dict) or set(properties) != property_fields:
        raise ValueError("Invalid DOCX properties.")
    if any(
        value is not None and not isinstance(value, str)
        for name, value in properties.items()
        if name != "revision"
    ):
        raise ValueError("Invalid DOCX property value.")
    revision = properties["revision"]
    if revision is not None and type(revision) is not int:
        raise ValueError("Invalid DOCX revision.")

    raw_blocks = result["blocks"]
    if not isinstance(raw_blocks, list) or len(raw_blocks) > max_blocks:
        raise ValueError("Invalid DOCX block list.")
    blocks: list[DocxExtractionBlock] = []
    table_cell_count = 0
    output_bytes = sum(
        len(value.encode("utf-8")) for value in properties.values() if isinstance(value, str)
    )
    if properties["revision"] is not None:
        output_bytes += len(str(properties["revision"]).encode("utf-8"))
    for sequence_number, block in enumerate(raw_blocks):
        if not isinstance(block, dict) or set(block) != {
            "sequence_number",
            "block_type",
            "style",
            "text",
            "table_data",
        }:
            raise ValueError("Invalid DOCX block.")
        if (
            type(block["sequence_number"]) is not int
            or block["sequence_number"] != sequence_number
            or block["block_type"] not in {"heading", "paragraph", "table"}
            or (block["style"] is not None and not isinstance(block["style"], str))
            or not isinstance(block["text"], str)
        ):
            raise ValueError("Invalid DOCX block values.")
        table_data = block["table_data"]
        if table_data is not None:
            if block["block_type"] != "table" or not isinstance(table_data, list):
                raise ValueError("Invalid DOCX table data.")
            rows: list[tuple[str, ...]] = []
            for row in table_data:
                if not isinstance(row, list) or any(not isinstance(cell, str) for cell in row):
                    raise ValueError("Invalid DOCX table row.")
                table_cell_count += len(row)
                if table_cell_count > max_table_cells:
                    raise ValueError("DOCX result exceeds its table-cell limit.")
                rows.append(tuple(row))
            table_data = tuple(rows)
        output_bytes += len(block["text"].encode("utf-8"))
        if block["style"] is not None:
            output_bytes += len(block["style"].encode("utf-8"))
        if table_data is not None:
            output_bytes += sum(len(cell.encode("utf-8")) for row in table_data for cell in row)
        if output_bytes > max_output_bytes:
            raise ValueError("DOCX result exceeds its output limit.")
        blocks.append(
            DocxExtractionBlock(
                sequence_number=sequence_number,
                block_type=block["block_type"],
                style=block["style"],
                text=block["text"],
                table_data=table_data,
            )
        )
    return DocxExtractionResult(
        properties=DocxCoreProperties(**properties),
        blocks=tuple(blocks),
    )


def _docx_result_file_limit(settings: Settings) -> int:
    return int(
        settings.processing_docx_max_output_bytes * 6
        + settings.processing_docx_max_blocks * 128
        + settings.processing_docx_max_table_cells * 16
        + 65536
    )


def start_docx_parser_executions() -> None:
    """Reopen parser admission after a clean service restart."""

    global _DOCX_PARSER_ACCEPTING
    with _DOCX_PARSER_STATE_LOCK:
        if not _DOCX_PARSER_ACCEPTING and _DOCX_PARSER_ACTIVE:
            raise RuntimeError("DOCX parser children remain active after shutdown.")
        _DOCX_PARSER_ACCEPTING = True


def _run_docx_process(
    path: Path,
    *,
    settings: Settings,
    cancellation: threading.Event,
) -> DocxExtractionResult:
    try:
        source_stat = path.lstat()
    except OSError as error:
        raise InvalidDocxError("The DOCX source cannot be inspected.") from error
    if not stat.S_ISREG(source_stat.st_mode):
        raise InvalidDocxError("The DOCX source must be a regular file.")

    result_path = path.parent / "parser-result.json"
    try:
        result_path.touch(mode=0o600, exist_ok=False)
    except OSError:
        raise DocxProcessingInfrastructureError(
            "The isolated DOCX result file could not be prepared."
        ) from None

    result_file_limit = _docx_result_file_limit(settings)
    required = settings.app_env in {"staging", "production"}
    if sys.platform.startswith("linux"):
        try:
            prevent_parent_process_inspection()
        except ParserSandboxError:
            raise DocxProcessingInfrastructureError(
                "The service process could not be isolated from the DOCX parser."
            ) from None

    limits = {
        "max_input_bytes": settings.processing_docx_max_input_bytes,
        "max_archive_entries": settings.processing_docx_max_archive_entries,
        "max_archive_uncompressed_bytes": settings.processing_docx_max_archive_uncompressed_bytes,
        "max_output_bytes": settings.processing_docx_max_output_bytes,
        "max_blocks": settings.processing_docx_max_blocks,
        "max_table_cells": settings.processing_docx_max_table_cells,
    }
    command = build_parser_command(
        "backend.app.services.docx_extraction",
        "_docx_process_cli",
        [
            str(path),
            str(result_path),
            json.dumps(limits, separators=(",", ":")),
            "1" if required else "0",
            str(settings.processing_docx_max_memory_bytes),
            str(settings.processing_docx_cpu_limit_seconds),
            str(result_file_limit),
        ],
    )
    try:
        exit_code = run_parser_process(
            command,
            timeout_seconds=settings.processing_docx_timeout_seconds,
            cancellation=cancellation,
        )
    except ParserProcessTimeout as error:
        raise DocxResourceLimitError(
            "DOCX_PROCESSING_TIMEOUT",
            "DOCX parsing exceeded the configured time limit.",
        ) from error
    except ParserProcessCancelled as error:
        raise DocxProcessingInfrastructureError(
            "The DOCX parser was stopped during worker shutdown."
        ) from error
    except ParserProcessError as error:
        raise DocxProcessingInfrastructureError(
            "The isolated DOCX processor could not start or finish safely."
        ) from error

    if exit_code == -getattr(signal, "SIGXCPU", -1):
        raise DocxResourceLimitError(
            "DOCX_CPU_LIMIT_EXCEEDED",
            "DOCX parsing exceeded the configured CPU time limit.",
        )
    if exit_code == -getattr(signal, "SIGXFSZ", -1):
        raise DocxResourceLimitError(
            "DOCX_RESULT_LIMIT_EXCEEDED",
            "DOCX parser result exceeded its file-size limit.",
        )
    if exit_code == -getattr(signal, "SIGKILL", -1):
        raise DocxResourceLimitError(
            "DOCX_MEMORY_LIMIT_EXCEEDED",
            "DOCX parsing exceeded its operating-system memory limit.",
        )

    try:
        payload = read_parser_result(result_path, max_bytes=result_file_limit)
        status = payload.get("status")
        if status == "resource_limit":
            error_code = payload.get("error_code")
            message = payload.get("message")
            if (
                not isinstance(error_code, str)
                or not re.fullmatch(r"[A-Z0-9_]{1,80}", error_code)
                or not isinstance(message, str)
                or len(message) > 512
            ):
                raise ValueError("Invalid DOCX resource-limit code.")
            raise DocxResourceLimitError(error_code, message)
        if status == "unsupported":
            message = payload.get("message")
            if not isinstance(message, str) or len(message) > 512:
                raise ValueError("Invalid DOCX unsupported-result message.")
            raise UnsupportedDocxError(message)
        if status == "invalid":
            message = payload.get("message")
            if not isinstance(message, str) or len(message) > 512:
                raise ValueError("Invalid DOCX error message.")
            raise InvalidDocxError(message)
        if status == "sandbox_failed":
            raise DocxProcessingInfrastructureError(
                "The required DOCX parser sandbox could not be established."
            )
        if status != "complete" or exit_code != 0:
            raise DocxProcessingInfrastructureError(
                "The isolated DOCX processor failed to return a valid result."
            )
        return _docx_result_from_payload(
            payload.get("result"),
            max_blocks=settings.processing_docx_max_blocks,
            max_table_cells=settings.processing_docx_max_table_cells,
            max_output_bytes=settings.processing_docx_max_output_bytes,
        )
    except (OSError, ValueError, TypeError, KeyError, ParserProcessError):
        raise DocxProcessingInfrastructureError(
            "The isolated DOCX processor returned an invalid result."
        ) from None
    finally:
        with suppress(OSError):
            result_path.unlink()


def _docx_process_cli() -> None:
    arguments = sys.argv[1:]
    if len(arguments) != 7:
        return
    source_path, result_path, limits_json, required, memory_bytes, cpu_seconds, result_limit = (
        arguments
    )
    result_file = Path(result_path)
    try:
        limits = json.loads(limits_json)
        if not isinstance(limits, dict):
            raise ValueError("Invalid parser limits.")
        if sys.platform.startswith("linux"):
            apply_office_parser_sandbox(
                Path(source_path),
                result_file,
                memory_bytes=int(memory_bytes),
                cpu_seconds=int(cpu_seconds),
                output_bytes=int(result_limit),
            )
        elif required == "1":
            raise ParserSandboxError("The configured environment requires Linux isolation.")
        result = _extract_docx_sync(Path(source_path), **limits)
        write_parser_result(result_file, {"status": "complete", "result": result})
    except DocxResourceLimitError as error:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": error.error_code,
                "message": str(error)[:512],
            },
        )
    except UnsupportedDocxError as error:
        write_parser_result(
            result_file,
            {"status": "unsupported", "message": str(error)[:512]},
        )
    except InvalidDocxError as error:
        write_parser_result(result_file, {"status": "invalid", "message": str(error)[:512]})
    except MemoryError:
        write_parser_result(
            result_file,
            {"status": "resource_limit", "error_code": "DOCX_MEMORY_LIMIT_EXCEEDED"},
        )
    except ParserSandboxError:
        write_parser_result(result_file, {"status": "sandbox_failed"})
    except OSError as error:
        if error.errno == getattr(os, "EFBIG", 27):
            write_parser_result(
                result_file,
                {"status": "resource_limit", "error_code": "DOCX_RESULT_LIMIT_EXCEEDED"},
            )
        else:
            write_parser_result(result_file, {"status": "failed"})
    except Exception:
        write_parser_result(result_file, {"status": "failed"})


async def extract_docx(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: DocxInputDirectory,
) -> DocxExtractionResult:
    """Parse a bounded DOCX in a killable child without blocking the event loop."""

    effective_settings = settings or get_settings()
    if not _DOCX_PARSER_ADMISSION.acquire(blocking=False):
        raise DocxParserOverloadedError("All DOCX parser slots are currently occupied.")

    cancellation = threading.Event()
    try:
        input_directory.transfer_to_parser()
        with _DOCX_PARSER_STATE_LOCK:
            if not _DOCX_PARSER_ACCEPTING:
                raise DocxParserAdmissionClosedError(
                    "DOCX parser admission is closed for worker shutdown."
                )
            future: Future[DocxExtractionResult] = _DOCX_PARSER_EXECUTOR.submit(
                _run_docx_process,
                path,
                settings=effective_settings,
                cancellation=cancellation,
            )
            _DOCX_PARSER_ACTIVE[future] = cancellation
    except BaseException:
        _DOCX_PARSER_ADMISSION.release()
        input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[DocxExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            with _DOCX_PARSER_STATE_LOCK:
                _DOCX_PARSER_ACTIVE.pop(_future, None)
            _DOCX_PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future = _bridge_parser_future(future)
    try:
        return await asyncio.wait_for(
            asyncio.shield(wrapped_future),
            timeout=effective_settings.processing_docx_timeout_seconds,
        )
    except TimeoutError as exc:
        cancellation.set()
        raise DocxResourceLimitError(
            "DOCX_PROCESSING_TIMEOUT",
            "DOCX parsing exceeded the configured time limit.",
        ) from exc
    except asyncio.CancelledError:
        cancellation.set()
        raise
    except DocxExtractionError:
        raise
    except Exception as exc:
        raise InvalidDocxError("DOCX parsing failed.") from exc


async def shutdown_docx_parser_executions(timeout_seconds: float = 5.0) -> int:
    """Stop parser admission, terminate active children, and wait for their reaping."""

    global _DOCX_PARSER_ACCEPTING
    with _DOCX_PARSER_STATE_LOCK:
        _DOCX_PARSER_ACCEPTING = False
        active = tuple(_DOCX_PARSER_ACTIVE.items())
    for _future, cancellation in active:
        cancellation.set()
    if not active:
        return 0
    wrapped = [asyncio.wrap_future(future) for future, _event in active]
    try:
        await asyncio.wait_for(
            asyncio.gather(*wrapped, return_exceptions=True),
            timeout=max(0.0, timeout_seconds),
        )
    except TimeoutError:
        with _DOCX_PARSER_STATE_LOCK:
            return len(_DOCX_PARSER_ACTIVE)
    return 0
