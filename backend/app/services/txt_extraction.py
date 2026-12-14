import asyncio
import hashlib
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.services.text_content import contains_unsupported_text_controls

_TXT_PARSER_MAX_CONCURRENT = 2
_TXT_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_TXT_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-txt-parser",
)
_TXT_PARSER_ADMISSION = threading.BoundedSemaphore(_TXT_PARSER_MAX_CONCURRENT)


class TxtExtractionError(Exception):
    """Base exception for plain-text extraction failures."""


class TxtUnsupportedEncodingError(TxtExtractionError):
    """Raised when input is not valid UTF-8 or BOM-marked UTF-16."""


class TxtMalformedError(TxtExtractionError):
    """Raised when decoded text contains binary data or unsupported controls."""


class TxtResourceLimitError(TxtExtractionError):
    """Raised when a configured text-processing limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class TxtParserOverloadedError(TxtExtractionError):
    """Raised when all bounded text parser slots are in use."""


class TxtSourceIntegrityError(TxtExtractionError):
    """Raised when a temporary processing copy differs from its registered source."""


@dataclass(frozen=True, slots=True)
class TxtExtractionResult:
    encoding: str
    line_count: int
    character_count: int
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TxtExtractionPage:
    extraction: TxtExtraction
    lines: tuple[TxtExtractionLine, ...]
    next_after_sequence: int | None


class TxtInputDirectory:
    """Temporary text input whose cleanup transfers to an admitted parser thread."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory(prefix="forgestruct-txt-input-")
        self.path = Path(self._directory.name)
        self._lock = threading.Lock()
        self._owner = "caller"

    def transfer_to_parser(self) -> None:
        with self._lock:
            if self._owner != "caller":
                raise RuntimeError("Text input directory ownership has already transferred.")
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


def _extract_txt_sync(
    path: Path,
    settings: Settings,
    expected_size_bytes: int | None,
    expected_sha256: str | None,
) -> TxtExtractionResult:
    deadline = time.monotonic() + settings.processing_txt_timeout_seconds
    input_size = path.stat().st_size
    if expected_size_bytes is not None and input_size != expected_size_bytes:
        raise TxtSourceIntegrityError(
            "Text processing copy does not match the registered file size."
        )
    if input_size > settings.processing_txt_max_input_bytes:
        raise TxtResourceLimitError(
            "TXT_INPUT_LIMIT_EXCEEDED",
            "Text input exceeds the configured size limit.",
        )

    content = path.read_bytes()
    if expected_size_bytes is not None and len(content) != expected_size_bytes:
        raise TxtSourceIntegrityError(
            "Text processing copy does not match the registered file size."
        )
    if len(content) > settings.processing_txt_max_input_bytes:
        raise TxtResourceLimitError(
            "TXT_INPUT_LIMIT_EXCEEDED",
            "Text input exceeds the configured size limit.",
        )
    if expected_sha256 is not None and hashlib.sha256(content).hexdigest() != expected_sha256:
        raise TxtSourceIntegrityError(
            "Text processing copy does not match the registered checksum."
        )

    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif content.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    else:
        encoding = "utf-8"
    try:
        text = content.decode(encoding, errors="strict")
    except UnicodeDecodeError as error:
        raise TxtUnsupportedEncodingError(
            "Text input must be UTF-8 or BOM-marked UTF-16."
        ) from error

    if contains_unsupported_text_controls(text):
        raise TxtMalformedError(
            "Text input contains binary data or unsupported control characters."
        )

    lines = tuple(text.splitlines())
    if len(lines) > settings.processing_txt_max_lines:
        raise TxtResourceLimitError(
            "TXT_LINE_LIMIT_EXCEEDED",
            "Text input contains more lines than the configured limit.",
        )
    output_bytes = sum(len(line.encode("utf-8")) + 1 for line in lines)
    if output_bytes > settings.processing_txt_max_output_bytes:
        raise TxtResourceLimitError(
            "TXT_OUTPUT_LIMIT_EXCEEDED",
            "Extracted text exceeds the configured output limit.",
        )
    if time.monotonic() > deadline:
        raise TxtResourceLimitError(
            "TXT_PROCESSING_TIMEOUT",
            "Text processing exceeded the configured time limit.",
        )

    return TxtExtractionResult(
        encoding=encoding,
        line_count=len(lines),
        character_count=len(text),
        lines=lines,
    )


async def extract_txt(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: TxtInputDirectory,
    expected_size_bytes: int | None = None,
    expected_sha256: str | None = None,
) -> TxtExtractionResult:
    """Parse bounded plain text on an admitted parser thread."""

    effective_settings = settings or get_settings()
    if not _TXT_PARSER_ADMISSION.acquire(blocking=False):
        raise TxtParserOverloadedError("All text parser slots are currently occupied.")

    ownership_transferred = False
    try:
        input_directory.transfer_to_parser()
        ownership_transferred = True
        future: Future[TxtExtractionResult] = _TXT_PARSER_EXECUTOR.submit(
            _extract_txt_sync,
            path,
            effective_settings,
            expected_size_bytes,
            expected_sha256,
        )
    except BaseException:
        _TXT_PARSER_ADMISSION.release()
        if ownership_transferred:
            input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[TxtExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            _TXT_PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future: asyncio.Future[TxtExtractionResult] = asyncio.wrap_future(future)

    def consume_result(completed: asyncio.Future[TxtExtractionResult]) -> None:
        if not completed.cancelled():
            completed.exception()

    wrapped_future.add_done_callback(consume_result)
    try:
        return await asyncio.wait_for(
            asyncio.shield(wrapped_future),
            timeout=effective_settings.processing_txt_timeout_seconds,
        )
    except TimeoutError as error:
        raise TxtResourceLimitError(
            "TXT_PROCESSING_TIMEOUT",
            "Text processing exceeded the configured time limit.",
        ) from error
    except asyncio.CancelledError:
        raise
    except TxtExtractionError:
        raise
    except Exception as error:
        raise TxtMalformedError("Text input could not be parsed.") from error


async def get_txt_extraction_page(
    session: AsyncSession,
    file_asset_id: UUID,
    limit: int,
    after_sequence: int,
) -> TxtExtractionPage:
    """Fetch one bounded, ascending keyset page after successful completion."""

    statement = (
        select(ProcessingOperation, TxtExtraction, TxtExtractionLine)
        .select_from(ProcessingOperation)
        .outerjoin(
            TxtExtraction,
            TxtExtraction.processing_operation_id == ProcessingOperation.id,
        )
        .outerjoin(
            TxtExtractionLine,
            and_(
                TxtExtractionLine.extraction_id == TxtExtraction.id,
                TxtExtractionLine.sequence_number > after_sequence,
            ),
        )
        .where(
            ProcessingOperation.file_asset_id == file_asset_id,
            ProcessingOperation.operation_type == ProcessingOperationType.TXT_EXTRACTION,
        )
        .order_by(TxtExtractionLine.sequence_number.asc())
        .limit(limit + 1)
    )
    records = (await session.execute(statement)).all()
    if not records:
        raise TxtExtractionNotFoundError("Text extraction was not found for this file asset.")

    operation, extraction, _ = records[0]
    if operation.status != ProcessingOperationStatus.COMPLETED or extraction is None:
        raise TxtExtractionNotReadyError("Text extraction has not completed successfully.")

    lines = tuple(line for _, _, line in records if line is not None)
    has_more = len(lines) > limit
    items = lines[:limit]
    next_after_sequence = items[-1].sequence_number if has_more and items else None
    return TxtExtractionPage(
        extraction=extraction,
        lines=items,
        next_after_sequence=next_after_sequence,
    )


class TxtExtractionNotFoundError(TxtExtractionError):
    """Raised when no text extraction operation exists for the requested file."""


class TxtExtractionNotReadyError(TxtExtractionError):
    """Raised when the text extraction did not complete successfully."""
