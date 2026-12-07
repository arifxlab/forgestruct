import asyncio
import stat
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

_DOCX_PARSER_MAX_CONCURRENT = 2
_DOCX_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_DOCX_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-docx-parser",
)
_DOCX_PARSER_ADMISSION = threading.BoundedSemaphore(_DOCX_PARSER_MAX_CONCURRENT)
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


async def extract_docx(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: DocxInputDirectory,
) -> DocxExtractionResult:
    """Parse a bounded DOCX on a bounded worker thread without blocking the event loop."""

    effective_settings = settings or get_settings()
    if not _DOCX_PARSER_ADMISSION.acquire(blocking=False):
        raise DocxParserOverloadedError("All DOCX parser slots are currently occupied.")

    try:
        input_directory.transfer_to_parser()
        future: Future[DocxExtractionResult] = _DOCX_PARSER_EXECUTOR.submit(
            _extract_docx_sync,
            path,
            max_input_bytes=effective_settings.processing_docx_max_input_bytes,
            max_archive_entries=effective_settings.processing_docx_max_archive_entries,
            max_archive_uncompressed_bytes=(
                effective_settings.processing_docx_max_archive_uncompressed_bytes
            ),
            max_output_bytes=effective_settings.processing_docx_max_output_bytes,
            max_blocks=effective_settings.processing_docx_max_blocks,
            max_table_cells=effective_settings.processing_docx_max_table_cells,
        )
    except BaseException:
        _DOCX_PARSER_ADMISSION.release()
        input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[DocxExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            _DOCX_PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future = _bridge_parser_future(future)
    try:
        return await asyncio.wait_for(
            asyncio.shield(wrapped_future),
            timeout=effective_settings.processing_docx_timeout_seconds,
        )
    except TimeoutError as exc:
        raise DocxResourceLimitError(
            "DOCX_PROCESSING_TIMEOUT",
            "DOCX parsing exceeded the configured time limit.",
        ) from exc
    except asyncio.CancelledError:
        raise
    except DocxExtractionError:
        raise
    except Exception as exc:
        raise InvalidDocxError("DOCX parsing failed.") from exc
