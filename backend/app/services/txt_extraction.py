import asyncio
import errno
import hashlib
import json
import signal
import stat
import sys
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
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
    apply_text_parser_sandbox,
    prevent_parent_process_inspection,
)
from backend.app.services.text_content import contains_unsupported_text_controls

_TXT_PARSER_MAX_CONCURRENT = 2
_TXT_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_TXT_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-txt-process-supervisor",
)
_TXT_PARSER_ADMISSION = threading.BoundedSemaphore(_TXT_PARSER_MAX_CONCURRENT)
_TXT_PARSER_STATE_LOCK = threading.Lock()
_TXT_PARSER_ACTIVE: dict[Future[Any], threading.Event] = {}
_TXT_PARSER_ACCEPTING = True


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


class TxtParserAdmissionClosedError(TxtExtractionError):
    """Raised when TXT parser admission is closed for worker shutdown."""


class TxtProcessingInfrastructureError(TxtExtractionError):
    """Raised when isolated TXT parsing cannot start, finish, or clean up safely."""


class TxtSourceIntegrityError(TxtExtractionError):
    """Raised when a temporary processing copy differs from its registered source."""


@dataclass(frozen=True, slots=True)
class TxtExtractionResult:
    encoding: str
    line_count: int
    character_count: int
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _TxtParserLimits:
    max_input_bytes: int
    max_output_bytes: int
    max_lines: int
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class TxtExtractionPage:
    extraction: TxtExtraction
    lines: tuple[TxtExtractionLine, ...]
    next_after_sequence: int | None


class TxtInputDirectory:
    """Temporary text input whose cleanup transfers to an admitted parser process."""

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
    limits: _TxtParserLimits,
    expected_size_bytes: int | None,
    expected_sha256: str | None,
) -> TxtExtractionResult:
    deadline = time.monotonic() + limits.timeout_seconds
    input_size = path.stat().st_size
    if expected_size_bytes is not None and input_size != expected_size_bytes:
        raise TxtSourceIntegrityError(
            "Text processing copy does not match the registered file size."
        )
    if input_size > limits.max_input_bytes:
        raise TxtResourceLimitError(
            "TXT_INPUT_LIMIT_EXCEEDED",
            "Text input exceeds the configured size limit.",
        )

    content = path.read_bytes()
    if expected_size_bytes is not None and len(content) != expected_size_bytes:
        raise TxtSourceIntegrityError(
            "Text processing copy does not match the registered file size."
        )
    if len(content) > limits.max_input_bytes:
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
    if len(lines) > limits.max_lines:
        raise TxtResourceLimitError(
            "TXT_LINE_LIMIT_EXCEEDED",
            "Text input contains more lines than the configured limit.",
        )
    output_bytes = sum(len(line.encode("utf-8")) + 1 for line in lines)
    if output_bytes > limits.max_output_bytes:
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


def _txt_result_file_limit(settings: Settings) -> int:
    return int(
        settings.processing_txt_max_output_bytes * 2 + settings.processing_txt_max_lines * 2 + 4096
    )


def _txt_result_from_payload(payload: object, limits: _TxtParserLimits) -> TxtExtractionResult:
    if not isinstance(payload, dict):
        raise ValueError("Invalid TXT parser result.")
    encoding = payload.get("encoding")
    line_count = payload.get("line_count")
    character_count = payload.get("character_count")
    lines_payload = payload.get("lines")
    if (
        encoding not in {"utf-8", "utf-8-sig", "utf-16"}
        or isinstance(line_count, bool)
        or not isinstance(line_count, int)
        or isinstance(character_count, bool)
        or not isinstance(character_count, int)
        or not isinstance(lines_payload, list)
        or line_count != len(lines_payload)
        or line_count > limits.max_lines
        or character_count < 0
        or character_count > limits.max_input_bytes
        or any(not isinstance(line, str) for line in lines_payload)
    ):
        raise ValueError("Invalid TXT parser result fields.")
    lines = tuple(lines_payload)
    output_bytes = sum(len(line.encode("utf-8")) + 1 for line in lines)
    if (
        output_bytes > limits.max_output_bytes
        or sum(len(line) for line in lines) > character_count
        or contains_unsupported_text_controls("\n".join(lines))
    ):
        raise ValueError("TXT parser result exceeds its configured limits.")
    return TxtExtractionResult(encoding, line_count, character_count, lines)


def _run_txt_process(
    path: Path,
    *,
    settings: Settings,
    expected_size_bytes: int | None,
    expected_sha256: str | None,
    cancellation: threading.Event,
) -> TxtExtractionResult:
    try:
        source_stat = path.lstat()
    except OSError as error:
        raise TxtSourceIntegrityError("Text input cannot be inspected safely.") from error
    if not stat.S_ISREG(source_stat.st_mode):
        raise TxtSourceIntegrityError("Text input must be a regular file.")

    result_path = path.parent / "parser-result.json"
    try:
        result_path.touch(mode=0o600, exist_ok=False)
    except OSError:
        raise TxtProcessingInfrastructureError(
            "The isolated TXT result file could not be prepared."
        ) from None

    limits = _TxtParserLimits(
        max_input_bytes=settings.processing_txt_max_input_bytes,
        max_output_bytes=settings.processing_txt_max_output_bytes,
        max_lines=settings.processing_txt_max_lines,
        timeout_seconds=settings.processing_txt_timeout_seconds,
    )
    result_file_limit = _txt_result_file_limit(settings)
    required = settings.app_env in {"staging", "production"}
    try:
        if sys.platform.startswith("linux"):
            try:
                prevent_parent_process_inspection()
            except ParserSandboxError:
                raise TxtProcessingInfrastructureError(
                    "The service process could not be isolated from the TXT parser."
                ) from None

        command = build_parser_command(
            "backend.app.services.txt_extraction",
            "_txt_process_cli",
            [
                str(path),
                str(result_path),
                json.dumps(
                    {
                        "limits": {
                            "max_input_bytes": limits.max_input_bytes,
                            "max_output_bytes": limits.max_output_bytes,
                            "max_lines": limits.max_lines,
                            "timeout_seconds": limits.timeout_seconds,
                        },
                        "expected_size_bytes": expected_size_bytes,
                        "expected_sha256": expected_sha256,
                    },
                    separators=(",", ":"),
                ),
                "1" if required else "0",
                str(settings.processing_txt_max_memory_bytes),
                str(settings.processing_txt_cpu_limit_seconds),
                str(result_file_limit),
            ],
        )
        try:
            exit_code = run_parser_process(
                command,
                timeout_seconds=settings.processing_txt_timeout_seconds,
                cancellation=cancellation,
            )
        except ParserProcessTimeout as error:
            raise TxtResourceLimitError(
                "TXT_PROCESSING_TIMEOUT",
                "Text processing exceeded the configured time limit.",
            ) from error
        except ParserProcessCancelled as error:
            raise TxtProcessingInfrastructureError(
                "The TXT parser was stopped during worker shutdown."
            ) from error
        except ParserProcessError as error:
            raise TxtProcessingInfrastructureError(
                "The isolated TXT processor could not start or finish safely."
            ) from error

        if exit_code == -getattr(signal, "SIGXCPU", -1):
            raise TxtResourceLimitError(
                "TXT_CPU_LIMIT_EXCEEDED",
                "Text processing exceeded its operating-system CPU limit.",
            )
        if exit_code == -getattr(signal, "SIGXFSZ", -1):
            raise TxtResourceLimitError(
                "TXT_RESULT_LIMIT_EXCEEDED",
                "The TXT parser result exceeded its file-size limit.",
            )
        if exit_code == -getattr(signal, "SIGKILL", -1):
            raise TxtResourceLimitError(
                "TXT_MEMORY_LIMIT_EXCEEDED",
                "Text processing exceeded its operating-system memory limit.",
            )

        try:
            result = read_parser_result(result_path, max_bytes=result_file_limit)
            status = result.get("status")
            if status == "resource_limit":
                error_code = result.get("error_code")
                message = result.get("message")
                if (
                    not isinstance(error_code, str)
                    or not 1 <= len(error_code) <= 64
                    or not error_code.isascii()
                    or not error_code.replace("_", "").isalnum()
                    or not error_code.isupper()
                    or not isinstance(message, str)
                    or len(message) > 512
                ):
                    raise ValueError("Invalid TXT resource-limit result.")
                raise TxtResourceLimitError(error_code, message)
            if status == "unsupported_encoding":
                raise TxtUnsupportedEncodingError("Text input must be UTF-8 or BOM-marked UTF-16.")
            if status == "malformed":
                raise TxtMalformedError(
                    "Text input contains binary data or unsupported control characters."
                )
            if status == "source_integrity":
                raise TxtSourceIntegrityError(
                    "Text processing copy does not match its registered metadata."
                )
            if status == "sandbox_failed":
                raise TxtProcessingInfrastructureError(
                    "The required TXT parser sandbox could not be established."
                )
            if status != "complete" or exit_code != 0:
                raise TxtProcessingInfrastructureError(
                    "The isolated TXT processor failed to return a valid result."
                )
            return _txt_result_from_payload(result.get("result"), limits)
        except TxtExtractionError:
            raise
        except (OSError, ValueError, TypeError, KeyError, ParserProcessError):
            raise TxtProcessingInfrastructureError(
                "The isolated TXT processor returned an invalid result."
            ) from None
    finally:
        with suppress(OSError):
            result_path.unlink()


def _txt_process_cli() -> None:
    arguments = sys.argv[1:]
    if len(arguments) != 7:
        return
    source_path, result_path, limits_json, required, memory_bytes, cpu_seconds, result_limit = (
        arguments
    )
    result_file = Path(result_path)
    try:
        options = json.loads(limits_json)
        if not isinstance(options, dict) or not isinstance(options.get("limits"), dict):
            raise ValueError("Invalid TXT parser options.")
        limits = _TxtParserLimits(**options["limits"])
        expected_size_bytes = options.get("expected_size_bytes")
        expected_sha256 = options.get("expected_sha256")
        if expected_size_bytes is not None and (
            isinstance(expected_size_bytes, bool)
            or not isinstance(expected_size_bytes, int)
            or expected_size_bytes < 0
        ):
            raise ValueError("Invalid expected TXT source size.")
        if expected_sha256 is not None and not isinstance(expected_sha256, str):
            raise ValueError("Invalid expected TXT source checksum.")

        if sys.platform.startswith("linux"):
            apply_text_parser_sandbox(
                Path(source_path),
                result_file,
                memory_bytes=int(memory_bytes),
                cpu_seconds=int(cpu_seconds),
                output_bytes=int(result_limit),
            )
        elif required == "1":
            raise ParserSandboxError("The configured environment requires Linux isolation.")
        parsed = _extract_txt_sync(
            Path(source_path),
            limits,
            expected_size_bytes,
            expected_sha256,
        )
        write_parser_result(result_file, {"status": "complete", "result": parsed})
    except TxtResourceLimitError as error:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": error.error_code,
                "message": str(error)[:512],
            },
        )
    except TxtUnsupportedEncodingError:
        write_parser_result(result_file, {"status": "unsupported_encoding"})
    except TxtMalformedError:
        write_parser_result(result_file, {"status": "malformed"})
    except TxtSourceIntegrityError:
        write_parser_result(result_file, {"status": "source_integrity"})
    except MemoryError:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": "TXT_MEMORY_LIMIT_EXCEEDED",
                "message": "Text processing exceeded the configured memory limit.",
            },
        )
    except ParserSandboxError:
        write_parser_result(result_file, {"status": "sandbox_failed"})
    except OSError as error:
        if error.errno == errno.EFBIG:
            write_parser_result(
                result_file,
                {
                    "status": "resource_limit",
                    "error_code": "TXT_RESULT_LIMIT_EXCEEDED",
                    "message": "The TXT parser result exceeded its file-size limit.",
                },
            )
        else:
            write_parser_result(result_file, {"status": "failed"})
    except Exception:
        write_parser_result(result_file, {"status": "failed"})


async def extract_txt(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: TxtInputDirectory,
    expected_size_bytes: int | None = None,
    expected_sha256: str | None = None,
) -> TxtExtractionResult:
    """Parse bounded plain text in an admitted, killable child process."""

    effective_settings = settings or get_settings()
    if not _TXT_PARSER_ADMISSION.acquire(blocking=False):
        raise TxtParserOverloadedError("All text parser slots are currently occupied.")

    cancellation = threading.Event()
    ownership_transferred = False
    try:
        input_directory.transfer_to_parser()
        ownership_transferred = True
        with _TXT_PARSER_STATE_LOCK:
            if not _TXT_PARSER_ACCEPTING:
                raise TxtParserAdmissionClosedError(
                    "TXT parser admission is closed for worker shutdown."
                )
            future: Future[TxtExtractionResult] = _TXT_PARSER_EXECUTOR.submit(
                _run_txt_process,
                path,
                settings=effective_settings,
                expected_size_bytes=expected_size_bytes,
                expected_sha256=expected_sha256,
                cancellation=cancellation,
            )
            _TXT_PARSER_ACTIVE[future] = cancellation
    except BaseException:
        _TXT_PARSER_ADMISSION.release()
        if ownership_transferred:
            input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[TxtExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            with _TXT_PARSER_STATE_LOCK:
                _TXT_PARSER_ACTIVE.pop(_future, None)
            _TXT_PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future: asyncio.Future[TxtExtractionResult] = asyncio.wrap_future(future)

    def consume_result(completed: asyncio.Future[TxtExtractionResult]) -> None:
        if not completed.cancelled():
            completed.exception()

    wrapped_future.add_done_callback(consume_result)
    try:
        return await asyncio.shield(wrapped_future)
    except asyncio.CancelledError:
        cancellation.set()
        raise
    except TxtExtractionError:
        raise
    except Exception as error:
        raise TxtProcessingInfrastructureError("Text processing failed safely.") from error


def start_txt_parser_executions() -> None:
    """Reopen TXT parser admission after a clean service restart."""

    global _TXT_PARSER_ACCEPTING
    with _TXT_PARSER_STATE_LOCK:
        if not _TXT_PARSER_ACCEPTING and _TXT_PARSER_ACTIVE:
            raise RuntimeError("TXT parser children remain active after shutdown.")
        _TXT_PARSER_ACCEPTING = True


async def shutdown_txt_parser_executions(timeout_seconds: float = 5.0) -> int:
    """Stop TXT parser admission, terminate active children, and wait for reaping."""

    global _TXT_PARSER_ACCEPTING
    with _TXT_PARSER_STATE_LOCK:
        _TXT_PARSER_ACCEPTING = False
        active = tuple(_TXT_PARSER_ACTIVE.items())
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
        with _TXT_PARSER_STATE_LOCK:
            return len(_TXT_PARSER_ACTIVE)
    return 0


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
