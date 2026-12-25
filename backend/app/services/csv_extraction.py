from __future__ import annotations

import asyncio
import csv
import ctypes
import errno
import io
import json
import signal
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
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
    apply_csv_parser_sandbox,
    prevent_parent_process_inspection,
)

_CSV_FIELD_SIZE_LIMIT_LOCK = threading.Lock()
_CSV_FIELD_SIZE_LIMIT_MAX = min(
    sys.maxsize,
    (1 << (ctypes.sizeof(ctypes.c_long) * 8 - 1)) - 1,
)
_CSV_PARSER_MAX_CONCURRENT = 2
_CSV_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_CSV_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-csv-process-supervisor",
)
_CSV_PARSER_ADMISSION = threading.BoundedSemaphore(_CSV_PARSER_MAX_CONCURRENT)
_CSV_PARSER_STATE_LOCK = threading.Lock()
_CSV_PARSER_ACTIVE: dict[Future[Any], threading.Event] = {}
_CSV_PARSER_ACCEPTING = True


@contextmanager
def csv_field_size_limit(max_cell_bytes: int) -> Iterator[None]:
    """Set the process-global CSV parser field cap without racing other parsers."""

    field_size_limit = min(max_cell_bytes + 1, sys.maxsize, _CSV_FIELD_SIZE_LIMIT_MAX)
    with _CSV_FIELD_SIZE_LIMIT_LOCK:
        previous_field_size_limit = csv.field_size_limit()
        try:
            csv.field_size_limit(field_size_limit)
            yield
        finally:
            csv.field_size_limit(previous_field_size_limit)


class CsvExtractionError(Exception):
    """Base exception for CSV extraction failures."""


class CsvUnsupportedEncodingError(CsvExtractionError):
    """Raised when input is not valid UTF-8, optionally preceded by a BOM."""


class CsvMalformedError(CsvExtractionError):
    """Raised when input does not follow the supported comma CSV syntax."""


class CsvResourceLimitError(CsvExtractionError):
    """Raised when a configured CSV processing limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class CsvParserOverloadedError(CsvExtractionError):
    """Raised when all bounded CSV parser slots are in use."""


class CsvParserAdmissionClosedError(CsvExtractionError):
    """Raised when CSV parser admission is closed for worker shutdown."""


class CsvProcessingInfrastructureError(CsvExtractionError):
    """Raised when isolated CSV parsing cannot start, finish, or clean up safely."""


class CsvExtractionNotFoundError(CsvExtractionError):
    """Raised when no CSV extraction operation exists for the requested file."""


class CsvExtractionNotReadyError(CsvExtractionError):
    """Raised when a CSV extraction has not successfully completed."""


@dataclass(frozen=True, slots=True)
class CsvExtractionResult:
    encoding: str
    delimiter: str
    rows: tuple[tuple[str, ...], ...]
    row_count: int
    column_count: int


@dataclass(frozen=True, slots=True)
class _CsvParserLimits:
    max_input_bytes: int
    max_rows: int
    max_columns: int
    max_cells: int
    max_cell_bytes: int
    max_output_bytes: int
    timeout_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> _CsvParserLimits:
        return cls(
            max_input_bytes=settings.processing_csv_max_input_bytes,
            max_rows=settings.processing_csv_max_rows,
            max_columns=settings.processing_csv_max_columns,
            max_cells=settings.processing_csv_max_cells,
            max_cell_bytes=settings.processing_csv_max_cell_bytes,
            max_output_bytes=settings.processing_csv_max_output_bytes,
            timeout_seconds=settings.processing_csv_timeout_seconds,
        )


class CsvInputDirectory:
    """Temporary CSV input whose cleanup transfers to an admitted parser process."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory(prefix="forgestruct-csv-input-")
        self.path = Path(self._directory.name)
        self._lock = threading.Lock()
        self._owner = "caller"

    def transfer_to_parser(self) -> None:
        with self._lock:
            if self._owner != "caller":
                raise RuntimeError("CSV input directory ownership has already transferred.")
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


@dataclass(frozen=True, slots=True)
class CsvExtractionPage:
    extraction: CsvExtraction
    rows: tuple[CsvExtractionRow, ...]
    next_after_sequence: int | None


async def get_csv_extraction_page(
    session: AsyncSession,
    file_asset_id: UUID,
    limit: int,
    after_sequence: int,
) -> CsvExtractionPage:
    """Fetch one bounded, ascending keyset page after successful completion."""

    statement = (
        select(ProcessingOperation, CsvExtraction, CsvExtractionRow)
        .select_from(ProcessingOperation)
        .outerjoin(
            CsvExtraction,
            CsvExtraction.processing_operation_id == ProcessingOperation.id,
        )
        .outerjoin(
            CsvExtractionRow,
            and_(
                CsvExtractionRow.extraction_id == CsvExtraction.id,
                CsvExtractionRow.sequence_number > after_sequence,
            ),
        )
        .where(
            ProcessingOperation.file_asset_id == file_asset_id,
            ProcessingOperation.operation_type == ProcessingOperationType.CSV_EXTRACTION,
        )
        .order_by(CsvExtractionRow.sequence_number.asc())
        .limit(limit + 1)
    )
    records = (await session.execute(statement)).all()
    if not records:
        raise CsvExtractionNotFoundError("CSV extraction was not found for this file asset.")

    operation, extraction, _ = records[0]
    if operation.status != ProcessingOperationStatus.COMPLETED or extraction is None:
        raise CsvExtractionNotReadyError("CSV extraction has not completed successfully.")

    rows = tuple(row for _, _, row in records if row is not None)
    has_more = len(rows) > limit
    items = rows[:limit]
    next_after_sequence = items[-1].sequence_number if has_more and items else None
    return CsvExtractionPage(
        extraction=extraction,
        rows=items,
        next_after_sequence=next_after_sequence,
    )


def _preflight_csv_resource_limits(
    source: BinaryIO,
    max_input_bytes: int,
    max_cell_bytes: int,
    max_columns: int,
    check_deadline: Callable[[], None],
) -> None:
    """Check cell and column bounds using constant-memory CSV quote state."""

    field_start = 0
    unquoted_field = 1
    quoted_field = 2
    after_quote = 3
    invalid_syntax = 4
    state = field_start
    record_started = False
    column_count = 0
    cell_bytes = 0
    skip_lf = False
    input_bytes = 0

    def start_record() -> None:
        nonlocal record_started, column_count
        if not record_started:
            record_started = True
            column_count = 1
            if column_count > max_columns:
                raise CsvResourceLimitError(
                    "CSV_COLUMN_LIMIT_EXCEEDED",
                    "CSV input exceeds the configured column limit.",
                )

    def next_column() -> None:
        nonlocal column_count, cell_bytes
        start_record()
        column_count += 1
        cell_bytes = 0
        if column_count > max_columns:
            raise CsvResourceLimitError(
                "CSV_COLUMN_LIMIT_EXCEEDED",
                "CSV input exceeds the configured column limit.",
            )

    def add_cell_byte() -> None:
        nonlocal cell_bytes
        cell_bytes += 1
        if cell_bytes > max_cell_bytes:
            raise CsvResourceLimitError(
                "CSV_CELL_SIZE_LIMIT_EXCEEDED",
                "CSV input exceeds the configured cell size limit.",
            )

    def finish_record() -> None:
        nonlocal state, record_started, column_count, cell_bytes
        state = field_start
        record_started = False
        column_count = 0
        cell_bytes = 0

    def consume_byte(value: int) -> None:
        nonlocal state, skip_lf

        if skip_lf:
            skip_lf = False
            if value == 0x0A:
                return

        if state == invalid_syntax:
            return

        if state == quoted_field:
            if value == 0x22:
                state = after_quote
            else:
                add_cell_byte()
            return

        if state == after_quote:
            if value == 0x22:
                add_cell_byte()
                state = quoted_field
            elif value == 0x2C:
                next_column()
                state = field_start
            elif value in (0x0A, 0x0D):
                finish_record()
                if value == 0x0D:
                    skip_lf = True
            else:
                state = invalid_syntax
            return

        if value in (0x0A, 0x0D):
            finish_record()
            if value == 0x0D:
                skip_lf = True
            return

        if value == 0x2C:
            next_column()
            state = field_start
            return

        if state == field_start and value == 0x22:
            start_record()
            state = quoted_field
            return

        start_record()
        add_cell_byte()
        state = unquoted_field

    def consume_chunk(chunk: bytes) -> None:
        nonlocal input_bytes
        input_bytes += len(chunk)
        if input_bytes > max_input_bytes:
            raise CsvResourceLimitError(
                "CSV_INPUT_LIMIT_EXCEEDED",
                "CSV input exceeds the configured size limit.",
            )
        for value in chunk:
            consume_byte(value)

    check_deadline()
    prefix = source.read(3)
    check_deadline()
    if prefix == b"\xef\xbb\xbf":
        input_bytes = len(prefix)
        if input_bytes > max_input_bytes:
            raise CsvResourceLimitError(
                "CSV_INPUT_LIMIT_EXCEEDED",
                "CSV input exceeds the configured size limit.",
            )
    else:
        consume_chunk(prefix)

    while True:
        check_deadline()
        chunk = source.read(64 * 1024)
        if not chunk:
            break
        consume_chunk(chunk)
        check_deadline()


def parse_csv(path: Path, settings: Settings | None = None) -> CsvExtractionResult:
    """Parse bounded UTF-8 comma CSV without inferring or coercing cell values."""

    return _parse_csv_with_limits(path, _CsvParserLimits.from_settings(settings or get_settings()))


def _parse_csv_with_limits(path: Path, limits: _CsvParserLimits) -> CsvExtractionResult:
    input_size = path.stat().st_size
    if input_size > limits.max_input_bytes:
        raise CsvResourceLimitError(
            "CSV_INPUT_LIMIT_EXCEEDED",
            "CSV input exceeds the configured size limit.",
        )

    deadline = time.monotonic() + limits.timeout_seconds
    rows: list[tuple[str, ...]] = []
    total_cells = 0
    column_count = 0
    persisted_output_bytes = 0
    max_cell_bytes = limits.max_cell_bytes
    field_size_limit = min(max_cell_bytes + 1, sys.maxsize, _CSV_FIELD_SIZE_LIMIT_MAX)

    def check_deadline() -> None:
        if time.monotonic() > deadline:
            raise CsvResourceLimitError(
                "CSV_PROCESSING_TIMEOUT",
                "CSV processing exceeded the configured time limit.",
            )

    with _CSV_FIELD_SIZE_LIMIT_LOCK:
        previous_field_size_limit = csv.field_size_limit()
        try:
            csv.field_size_limit(field_size_limit)
            try:
                with path.open("rb") as binary_source:
                    _preflight_csv_resource_limits(
                        binary_source,
                        limits.max_input_bytes,
                        max_cell_bytes,
                        limits.max_columns,
                        check_deadline,
                    )
                    check_deadline()
                    binary_source.seek(0)
                    with io.TextIOWrapper(
                        binary_source,
                        encoding="utf-8-sig",
                        newline="",
                    ) as source:
                        reader = csv.reader(source, delimiter=",", strict=True)
                        for parsed_row in reader:
                            check_deadline()
                            if len(rows) >= limits.max_rows:
                                raise CsvResourceLimitError(
                                    "CSV_ROW_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured row limit.",
                                )
                            if len(parsed_row) > limits.max_columns:
                                raise CsvResourceLimitError(
                                    "CSV_COLUMN_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured column limit.",
                                )
                            total_cells += len(parsed_row)
                            if total_cells > limits.max_cells:
                                raise CsvResourceLimitError(
                                    "CSV_CELL_COUNT_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured cell count limit.",
                                )
                            for cell in parsed_row:
                                if "\x00" in cell:
                                    raise CsvMalformedError(
                                        "CSV contains an unsupported null character."
                                    )
                                if len(cell.encode("utf-8")) > max_cell_bytes:
                                    raise CsvResourceLimitError(
                                        "CSV_CELL_SIZE_LIMIT_EXCEEDED",
                                        "CSV input exceeds the configured cell size limit.",
                                    )

                            row = tuple(parsed_row)
                            persisted_output_bytes += len(
                                json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode(
                                    "utf-8"
                                )
                            )
                            if persisted_output_bytes > limits.max_output_bytes:
                                raise CsvResourceLimitError(
                                    "CSV_OUTPUT_LIMIT_EXCEEDED",
                                    "CSV extraction exceeds the configured output size limit.",
                                )
                            rows.append(row)
                            column_count = max(column_count, len(row))
                        check_deadline()
            except UnicodeDecodeError:
                raise CsvUnsupportedEncodingError("CSV input is not valid UTF-8.") from None
            except csv.Error:
                raise CsvMalformedError("CSV input is malformed.") from None
        finally:
            csv.field_size_limit(previous_field_size_limit)

    return CsvExtractionResult(
        encoding="utf-8",
        delimiter=",",
        rows=tuple(rows),
        row_count=len(rows),
        column_count=column_count,
    )


def _csv_result_file_limit(settings: Settings) -> int:
    return settings.processing_csv_max_output_bytes + settings.processing_csv_max_rows * 16 + 4096


def _csv_result_from_payload(payload: object, limits: _CsvParserLimits) -> CsvExtractionResult:
    if not isinstance(payload, dict):
        raise ValueError("Invalid CSV parser result.")
    encoding = payload.get("encoding")
    delimiter = payload.get("delimiter")
    row_count = payload.get("row_count")
    column_count = payload.get("column_count")
    rows_payload = payload.get("rows")
    if (
        encoding != "utf-8"
        or delimiter != ","
        or isinstance(row_count, bool)
        or not isinstance(row_count, int)
        or isinstance(column_count, bool)
        or not isinstance(column_count, int)
        or not isinstance(rows_payload, list)
        or row_count != len(rows_payload)
        or row_count > limits.max_rows
        or not 0 <= column_count <= limits.max_columns
    ):
        raise ValueError("Invalid CSV parser result fields.")

    rows: list[tuple[str, ...]] = []
    total_cells = 0
    persisted_output_bytes = 0
    observed_column_count = 0
    for row_payload in rows_payload:
        if not isinstance(row_payload, list) or any(
            not isinstance(cell, str) for cell in row_payload
        ):
            raise ValueError("Invalid CSV parser row.")
        if len(row_payload) > limits.max_columns:
            raise ValueError("CSV parser result exceeds its column limit.")
        total_cells += len(row_payload)
        if total_cells > limits.max_cells:
            raise ValueError("CSV parser result exceeds its cell-count limit.")
        for cell in row_payload:
            if "\x00" in cell or len(cell.encode("utf-8")) > limits.max_cell_bytes:
                raise ValueError("CSV parser result contains an invalid cell.")
        row = tuple(row_payload)
        persisted_output_bytes += len(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        if persisted_output_bytes > limits.max_output_bytes:
            raise ValueError("CSV parser result exceeds its output limit.")
        observed_column_count = max(observed_column_count, len(row))
        rows.append(row)
    if column_count != observed_column_count:
        raise ValueError("CSV parser result column count is inconsistent.")
    return CsvExtractionResult(
        encoding=encoding,
        delimiter=delimiter,
        rows=tuple(rows),
        row_count=row_count,
        column_count=column_count,
    )


def _run_csv_process(
    path: Path,
    *,
    settings: Settings,
    cancellation: threading.Event,
) -> CsvExtractionResult:
    try:
        source_stat = path.lstat()
    except OSError as error:
        raise CsvProcessingInfrastructureError("CSV input cannot be inspected safely.") from error
    if not stat.S_ISREG(source_stat.st_mode):
        raise CsvProcessingInfrastructureError("CSV input must be a regular file.")

    result_path = path.parent / "parser-result.json"
    try:
        result_path.touch(mode=0o600, exist_ok=False)
    except OSError:
        raise CsvProcessingInfrastructureError(
            "The isolated CSV result file could not be prepared."
        ) from None

    limits = _CsvParserLimits.from_settings(settings)
    result_file_limit = _csv_result_file_limit(settings)
    required = settings.app_env in {"staging", "production"}
    try:
        if sys.platform.startswith("linux"):
            try:
                prevent_parent_process_inspection()
            except ParserSandboxError:
                raise CsvProcessingInfrastructureError(
                    "The service process could not be isolated from the CSV parser."
                ) from None

        command = build_parser_command(
            "backend.app.services.csv_extraction",
            "_csv_process_cli",
            [
                str(path),
                str(result_path),
                json.dumps(
                    {
                        "limits": {
                            "max_input_bytes": limits.max_input_bytes,
                            "max_rows": limits.max_rows,
                            "max_columns": limits.max_columns,
                            "max_cells": limits.max_cells,
                            "max_cell_bytes": limits.max_cell_bytes,
                            "max_output_bytes": limits.max_output_bytes,
                            "timeout_seconds": limits.timeout_seconds,
                        },
                    },
                    separators=(",", ":"),
                ),
                "1" if required else "0",
                str(settings.processing_csv_max_memory_bytes),
                str(settings.processing_csv_cpu_limit_seconds),
                str(result_file_limit),
            ],
        )
        try:
            exit_code = run_parser_process(
                command,
                timeout_seconds=settings.processing_csv_timeout_seconds,
                cancellation=cancellation,
            )
        except ParserProcessTimeout as error:
            raise CsvResourceLimitError(
                "CSV_PROCESSING_TIMEOUT",
                "CSV processing exceeded the configured time limit.",
            ) from error
        except ParserProcessCancelled as error:
            raise CsvProcessingInfrastructureError(
                "The CSV parser was stopped during worker shutdown."
            ) from error
        except ParserProcessError as error:
            raise CsvProcessingInfrastructureError(
                "The isolated CSV processor could not start or finish safely."
            ) from error

        if exit_code == -getattr(signal, "SIGXCPU", -1):
            raise CsvResourceLimitError(
                "CSV_CPU_LIMIT_EXCEEDED",
                "CSV processing exceeded its operating-system CPU limit.",
            )
        if exit_code == -getattr(signal, "SIGXFSZ", -1):
            raise CsvResourceLimitError(
                "CSV_RESULT_LIMIT_EXCEEDED",
                "The CSV parser result exceeded its file-size limit.",
            )
        if exit_code == -getattr(signal, "SIGKILL", -1):
            raise CsvResourceLimitError(
                "CSV_MEMORY_LIMIT_EXCEEDED",
                "CSV processing exceeded its operating-system memory limit.",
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
                    raise ValueError("Invalid CSV resource-limit result.")
                raise CsvResourceLimitError(error_code, message)
            if status == "unsupported_encoding":
                raise CsvUnsupportedEncodingError("CSV input is not valid UTF-8.")
            if status == "malformed":
                raise CsvMalformedError("CSV input is malformed.")
            if status == "sandbox_failed":
                raise CsvProcessingInfrastructureError(
                    "The required CSV parser sandbox could not be established."
                )
            if status != "complete" or exit_code != 0:
                raise CsvProcessingInfrastructureError(
                    "The isolated CSV processor failed to return a valid result."
                )
            return _csv_result_from_payload(result.get("result"), limits)
        except CsvExtractionError:
            raise
        except (OSError, ValueError, TypeError, KeyError, ParserProcessError):
            raise CsvProcessingInfrastructureError(
                "The isolated CSV processor returned an invalid result."
            ) from None
    finally:
        with suppress(OSError):
            result_path.unlink()


def _csv_process_cli() -> None:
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
            raise ValueError("Invalid CSV parser options.")
        limits = _CsvParserLimits(**options["limits"])
        if sys.platform.startswith("linux"):
            apply_csv_parser_sandbox(
                Path(source_path),
                result_file,
                memory_bytes=int(memory_bytes),
                cpu_seconds=int(cpu_seconds),
                output_bytes=int(result_limit),
            )
        elif required == "1":
            raise ParserSandboxError("The configured environment requires Linux isolation.")
        parsed = _parse_csv_with_limits(Path(source_path), limits)
        write_parser_result(result_file, {"status": "complete", "result": parsed})
    except CsvResourceLimitError as error:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": error.error_code,
                "message": str(error)[:512],
            },
        )
    except CsvUnsupportedEncodingError:
        write_parser_result(result_file, {"status": "unsupported_encoding"})
    except CsvMalformedError:
        write_parser_result(result_file, {"status": "malformed"})
    except MemoryError:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": "CSV_MEMORY_LIMIT_EXCEEDED",
                "message": "CSV processing exceeded the configured memory limit.",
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
                    "error_code": "CSV_RESULT_LIMIT_EXCEEDED",
                    "message": "The CSV parser result exceeded its file-size limit.",
                },
            )
        else:
            write_parser_result(result_file, {"status": "failed"})
    except Exception:
        write_parser_result(result_file, {"status": "failed"})


async def extract_csv_isolated(
    path: Path,
    settings: Settings,
    *,
    input_directory: CsvInputDirectory,
) -> CsvExtractionResult:
    """Parse bounded CSV in an admitted, killable child process."""

    if not _CSV_PARSER_ADMISSION.acquire(blocking=False):
        raise CsvParserOverloadedError("All CSV parser slots are currently occupied.")

    cancellation = threading.Event()
    ownership_transferred = False
    try:
        input_directory.transfer_to_parser()
        ownership_transferred = True
        with _CSV_PARSER_STATE_LOCK:
            if not _CSV_PARSER_ACCEPTING:
                raise CsvParserAdmissionClosedError(
                    "CSV parser admission is closed for worker shutdown."
                )
            future: Future[CsvExtractionResult] = _CSV_PARSER_EXECUTOR.submit(
                _run_csv_process,
                path,
                settings=settings,
                cancellation=cancellation,
            )
            _CSV_PARSER_ACTIVE[future] = cancellation
    except BaseException:
        _CSV_PARSER_ADMISSION.release()
        if ownership_transferred:
            input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[CsvExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            with _CSV_PARSER_STATE_LOCK:
                _CSV_PARSER_ACTIVE.pop(_future, None)
            _CSV_PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future: asyncio.Future[CsvExtractionResult] = asyncio.wrap_future(future)

    def consume_result(done: asyncio.Future[CsvExtractionResult]) -> None:
        if done.cancelled():
            return
        with suppress(BaseException):
            done.result()

    wrapped_future.add_done_callback(consume_result)
    try:
        return await asyncio.shield(wrapped_future)
    except asyncio.CancelledError:
        cancellation.set()
        raise
    except CsvExtractionError:
        raise
    except Exception as error:
        raise CsvProcessingInfrastructureError("CSV processing failed safely.") from error


def start_csv_parser_executions() -> None:
    """Reopen CSV parser admission after a clean service restart."""

    global _CSV_PARSER_ACCEPTING
    with _CSV_PARSER_STATE_LOCK:
        if not _CSV_PARSER_ACCEPTING and _CSV_PARSER_ACTIVE:
            raise RuntimeError("CSV parser children remain active after shutdown.")
        _CSV_PARSER_ACCEPTING = True


async def shutdown_csv_parser_executions(timeout_seconds: float = 5.0) -> int:
    """Stop CSV parser admission, terminate active children, and wait for reaping."""

    global _CSV_PARSER_ACCEPTING
    with _CSV_PARSER_STATE_LOCK:
        _CSV_PARSER_ACCEPTING = False
        active = tuple(_CSV_PARSER_ACTIVE.items())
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
        with _CSV_PARSER_STATE_LOCK:
            return len(_CSV_PARSER_ACTIVE)
    return 0
