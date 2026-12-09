import csv
import ctypes
import sys
import time
from pathlib import Path

import pytest
from backend.app.core.config import Settings
from backend.app.services import csv_extraction
from backend.app.services.csv_extraction import (
    CsvMalformedError,
    CsvResourceLimitError,
    CsvUnsupportedEncodingError,
    parse_csv,
)


def build_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "postgres_password": "test-postgres-password",
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/1",
        "celery_result_backend": "redis://localhost:6379/2",
        "secret_key": "test-secret-key",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_parses_comma_csv_quotes_newlines_and_keeps_values_as_inert_strings(
    tmp_path: Path,
) -> None:
    source = tmp_path / "values.csv"
    source.write_text(
        'name,quoted,formula\r\n"line one\nline two","say ""hello""","=SUM(1,2)"\r\n',
        encoding="utf-8",
        newline="",
    )

    result = parse_csv(source, build_settings())

    assert result.rows == (
        ("name", "quoted", "formula"),
        ("line one\nline two", 'say "hello"', "=SUM(1,2)"),
    )
    assert result.row_count == 2
    assert result.column_count == 3
    assert all(isinstance(cell, str) for row in result.rows for cell in row)


def test_accepts_lf_unicode_bom_and_preserves_blank_and_ragged_records(tmp_path: Path) -> None:
    source = tmp_path / "records.csv"
    source.write_bytes("\ufeffcafé,東京\n\nlast\n".encode("utf-8"))

    result = parse_csv(source, build_settings())

    assert result.rows == (("café", "東京"), (), ("last",))
    assert result.row_count == 3
    assert result.column_count == 2
    assert result.encoding == "utf-8"
    assert result.delimiter == ","


def test_empty_file_has_no_records(tmp_path: Path) -> None:
    source = tmp_path / "empty.csv"
    source.write_bytes(b"")

    result = parse_csv(source, build_settings())

    assert result.rows == ()
    assert result.row_count == 0
    assert result.column_count == 0


def test_rejects_malformed_quoting(tmp_path: Path) -> None:
    source = tmp_path / "malformed.csv"
    source.write_text('"not closed', encoding="utf-8")

    with pytest.raises(CsvMalformedError):
        parse_csv(source, build_settings())


def test_rejects_non_utf8_input(tmp_path: Path) -> None:
    source = tmp_path / "legacy.csv"
    source.write_bytes(b"name\n\xff")

    with pytest.raises(CsvUnsupportedEncodingError):
        parse_csv(source, build_settings())


@pytest.mark.parametrize(
    ("contents", "setting", "limit", "error_code"),
    [
        (b"12345", "processing_csv_max_input_bytes", 4, "CSV_INPUT_LIMIT_EXCEEDED"),
        (b"a\nb", "processing_csv_max_rows", 1, "CSV_ROW_LIMIT_EXCEEDED"),
        (b"a,b", "processing_csv_max_columns", 1, "CSV_COLUMN_LIMIT_EXCEEDED"),
        (b"a,b", "processing_csv_max_cells", 1, "CSV_CELL_COUNT_LIMIT_EXCEEDED"),
        (b"abc", "processing_csv_max_cell_bytes", 2, "CSV_CELL_SIZE_LIMIT_EXCEEDED"),
        (b"a", "processing_csv_max_output_bytes", 4, "CSV_OUTPUT_LIMIT_EXCEEDED"),
    ],
)
def test_enforces_each_size_and_shape_limit(
    tmp_path: Path,
    contents: bytes,
    setting: str,
    limit: int,
    error_code: str,
) -> None:
    source = tmp_path / "bounded.csv"
    source.write_bytes(contents)

    with pytest.raises(CsvResourceLimitError) as error:
        parse_csv(source, build_settings(**{setting: limit}))

    assert error.value.error_code == error_code


def test_rejects_oversized_field_before_csv_reader_is_invoked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "oversized-field.csv"
    source.write_bytes(b'"' + b"x" * 4096 + b'"')

    def reject_reader(*args: object, **kwargs: object) -> None:
        pytest.fail("csv.reader must not run for an oversized field")

    monkeypatch.setattr(csv_extraction.csv, "reader", reject_reader)

    with pytest.raises(CsvResourceLimitError) as error:
        parse_csv(source, build_settings(processing_csv_max_cell_bytes=32))

    assert error.value.error_code == "CSV_CELL_SIZE_LIMIT_EXCEEDED"


def test_rejects_excessive_columns_before_csv_reader_is_invoked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "wide-record.csv"
    source.write_bytes(b"," * 100_000)

    def reject_reader(*args: object, **kwargs: object) -> None:
        pytest.fail("csv.reader must not run for an excessively wide record")

    monkeypatch.setattr(csv_extraction.csv, "reader", reject_reader)

    with pytest.raises(CsvResourceLimitError) as error:
        parse_csv(source, build_settings(processing_csv_max_columns=4))

    assert error.value.error_code == "CSV_COLUMN_LIMIT_EXCEEDED"


def test_preflight_preserves_quoted_delimiters_escapes_and_multiline_cells(
    tmp_path: Path,
) -> None:
    source = tmp_path / "quoted-limits.csv"
    source.write_bytes(b'"a,b","x""y","line1\r\nline2"\n')

    result = parse_csv(
        source,
        build_settings(
            processing_csv_max_columns=3,
            processing_csv_max_cell_bytes=12,
        ),
    )

    assert result.rows == (("a,b", 'x"y', "line1\r\nline2"),)


def test_preflight_handles_standalone_carriage_return_records(tmp_path: Path) -> None:
    source = tmp_path / "carriage-return.csv"
    source.write_bytes(b'first,second\rone,two\r"line\rbreak",value\r')

    result = parse_csv(source, build_settings())

    assert result.rows == (
        ("first", "second"),
        ("one", "two"),
        ("line\rbreak", "value"),
    )


@pytest.mark.parametrize(
    ("contents", "max_cell_bytes", "expected_rows", "error_code"),
    [
        (b"\xef\xbb\xbf\xc3\xa9", 2, (("é",),), None),
        ("東京".encode(), 6, (("東京",),), None),
        ("東京".encode(), 5, None, "CSV_CELL_SIZE_LIMIT_EXCEEDED"),
    ],
)
def test_preflight_counts_utf8_cell_bytes_and_excludes_leading_bom(
    tmp_path: Path,
    contents: bytes,
    max_cell_bytes: int,
    expected_rows: tuple[tuple[str, ...], ...] | None,
    error_code: str | None,
) -> None:
    source = tmp_path / "unicode-boundary.csv"
    source.write_bytes(contents)

    if error_code is not None:
        with pytest.raises(CsvResourceLimitError) as error:
            parse_csv(
                source,
                build_settings(processing_csv_max_cell_bytes=max_cell_bytes),
            )
        assert error.value.error_code == error_code
        return

    result = parse_csv(
        source,
        build_settings(processing_csv_max_cell_bytes=max_cell_bytes),
    )
    assert result.rows == expected_rows


def test_sets_bounded_csv_field_limit_and_restores_it_after_success_and_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous_limit = csv.field_size_limit()
    platform_field_limit_max = min(
        sys.maxsize,
        (1 << (ctypes.sizeof(ctypes.c_long) * 8 - 1)) - 1,
    )
    actual_field_size_limit = csv.field_size_limit
    requested_limits: list[int] = []

    def track_field_size_limit(limit: int | None = None) -> int:
        if limit is not None:
            requested_limits.append(limit)
            return actual_field_size_limit(limit)
        return actual_field_size_limit()

    monkeypatch.setattr(csv_extraction.csv, "field_size_limit", track_field_size_limit)

    valid_source = tmp_path / "field-limit-success.csv"
    valid_source.write_text("value", encoding="utf-8")
    assert parse_csv(valid_source, build_settings(processing_csv_max_cell_bytes=7)).rows == (
        ("value",),
    )
    assert csv.field_size_limit() == previous_limit

    malformed_source = tmp_path / "field-limit-failure.csv"
    malformed_source.write_text('"bad', encoding="utf-8")
    with pytest.raises(CsvMalformedError):
        parse_csv(malformed_source, build_settings(processing_csv_max_cell_bytes=7))
    assert csv.field_size_limit() == previous_limit

    empty_source = tmp_path / "field-limit-capped.csv"
    empty_source.write_bytes(b"")
    parse_csv(
        empty_source,
        build_settings(processing_csv_max_cell_bytes=sys.maxsize + 1),
    )

    assert csv.field_size_limit() == previous_limit
    assert requested_limits == [
        8,
        previous_limit,
        8,
        previous_limit,
        platform_field_limit_max,
        previous_limit,
    ]


def test_checks_deadline_between_preflight_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "chunk-timeout.csv"
    source.write_bytes(b"x" * (64 * 1024 + 1))
    clock_values = iter((0.0, 0.0, 0.0, 0.0, 0.0, 1.0))
    monkeypatch.setattr(csv_extraction.time, "monotonic", lambda: next(clock_values))

    def reject_reader(*args: object, **kwargs: object) -> None:
        pytest.fail("csv.reader must not run after the preflight deadline expires")

    monkeypatch.setattr(csv_extraction.csv, "reader", reject_reader)

    with pytest.raises(CsvResourceLimitError) as error:
        parse_csv(
            source,
            build_settings(
                processing_csv_max_cell_bytes=70 * 1024,
                processing_csv_timeout_seconds=0.5,
            ),
        )

    assert error.value.error_code == "CSV_PROCESSING_TIMEOUT"


def test_enforces_processing_duration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "timeout.csv"
    source.write_text("value\n", encoding="utf-8")
    clock_values = iter((0.0, 1.0))
    monkeypatch.setattr(time, "monotonic", lambda: next(clock_values))

    with pytest.raises(CsvResourceLimitError) as error:
        parse_csv(
            source,
            build_settings(processing_csv_timeout_seconds=0.5),
        )

    assert error.value.error_code == "CSV_PROCESSING_TIMEOUT"
