import csv
import ctypes
import io
import json
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation

_CSV_FIELD_SIZE_LIMIT_LOCK = threading.Lock()
_CSV_FIELD_SIZE_LIMIT_MAX = min(
    sys.maxsize,
    (1 << (ctypes.sizeof(ctypes.c_long) * 8 - 1)) - 1,
)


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

    effective_settings = settings or get_settings()
    input_size = path.stat().st_size
    if input_size > effective_settings.processing_csv_max_input_bytes:
        raise CsvResourceLimitError(
            "CSV_INPUT_LIMIT_EXCEEDED",
            "CSV input exceeds the configured size limit.",
        )

    deadline = time.monotonic() + effective_settings.processing_csv_timeout_seconds
    rows: list[tuple[str, ...]] = []
    total_cells = 0
    column_count = 0
    persisted_output_bytes = 0
    max_cell_bytes = max(0, effective_settings.processing_csv_max_cell_bytes)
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
                        effective_settings.processing_csv_max_input_bytes,
                        max_cell_bytes,
                        effective_settings.processing_csv_max_columns,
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
                            if len(rows) >= effective_settings.processing_csv_max_rows:
                                raise CsvResourceLimitError(
                                    "CSV_ROW_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured row limit.",
                                )
                            if len(parsed_row) > effective_settings.processing_csv_max_columns:
                                raise CsvResourceLimitError(
                                    "CSV_COLUMN_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured column limit.",
                                )
                            total_cells += len(parsed_row)
                            if total_cells > effective_settings.processing_csv_max_cells:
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
                            if (
                                persisted_output_bytes
                                > effective_settings.processing_csv_max_output_bytes
                            ):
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
