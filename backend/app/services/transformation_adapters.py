"""Bounded deterministic adapters for the supported file transformations."""

import csv
import html
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO, StringIO
from typing import Any
from zipfile import ZipFile, ZipInfo

from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.cell import WriteOnlyCell  # type: ignore[import-untyped]

from backend.app.models.xlsx_extraction import XlsxExtractionCell, XlsxExtractionWorksheet
from backend.app.services.csv_extraction import csv_field_size_limit
from backend.app.services.json_csv_transformer import serialize_json_as_csv
from backend.app.services.transformation_engine import (
    TransformationDefinition,
    TransformationFormat,
    TransformationInput,
)

CSV_TO_XLSX_TRANSFORMATION_ID = "csv-to-xlsx"
JSON_TO_XLSX_TRANSFORMATION_ID = "json-to-xlsx"
XLSX_TO_JSON_TRANSFORMATION_ID = "xlsx-to-json"
JSON_TO_HTML_TRANSFORMATION_ID = "json-to-html"
CSV_TO_HTML_TRANSFORMATION_ID = "csv-to-html"

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLSX_MAX_CELL_CHARACTERS = 32_767


class TransformationAdapterError(ValueError):
    """Base exception for malformed input to an added transformation adapter."""


class TransformationAdapterResourceLimitError(TransformationAdapterError):
    """Raised when adapter input or output exceeds a configured bound."""


@dataclass(frozen=True, slots=True)
class PersistedWorksheet:
    worksheet: XlsxExtractionWorksheet
    cells: Sequence[XlsxExtractionCell]


@dataclass(frozen=True, slots=True)
class PersistedWorkbook:
    extraction_title: str | None
    extraction_creator: str | None
    date_system: str
    worksheets: Sequence[PersistedWorksheet]


def _positive_limit(options: Mapping[str, object], name: str) -> int:
    value = options.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise TransformationAdapterError(f"Transformation requires a positive {name} limit.")
    return value


def _decode_csv(payload: object, encoding: object) -> str:
    if not isinstance(payload, bytes):
        raise TransformationAdapterError("CSV input must be bytes.")
    if encoding not in {"utf-8", "utf-8-sig"}:
        raise TransformationAdapterError("CSV encoding must be UTF-8 or UTF-8 with a BOM.")
    try:
        return payload.decode(encoding, errors="strict")
    except UnicodeError as error:
        raise TransformationAdapterError(
            "CSV input is not valid for the selected encoding."
        ) from error


def _csv_reader(payload: object, options: Mapping[str, object]) -> Iterator[list[str]]:
    text = _decode_csv(payload, options.get("encoding"))
    delimiter = options.get("delimiter")
    if (
        not isinstance(delimiter, str)
        or len(delimiter) != 1
        or delimiter in {'"', "\r", "\n", "\x00"}
    ):
        raise TransformationAdapterError("CSV delimiter must be one non-quote character.")
    return csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)


def _csv_rows(
    payload: object,
    options: Mapping[str, object],
) -> tuple[Iterator[list[str]], int, int, int, int, int]:
    return (
        _csv_reader(payload, options),
        _positive_limit(options, "max_rows"),
        _positive_limit(options, "max_columns"),
        _positive_limit(options, "max_cells"),
        _positive_limit(options, "max_cell_bytes"),
        _positive_limit(options, "max_output_bytes"),
    )


def _check_cell_limits(
    row: Sequence[str],
    max_cell_bytes: int,
    *,
    max_cell_characters: int | None = None,
) -> None:
    if any(len(value.encode("utf-8")) > max_cell_bytes for value in row):
        raise TransformationAdapterResourceLimitError("CSV input exceeds the cell size limit.")
    if max_cell_characters is not None and any(len(value) > max_cell_characters for value in row):
        raise TransformationAdapterResourceLimitError(
            "CSV input exceeds the XLSX cell character limit."
        )


def _raise_csv_error(error: csv.Error) -> None:
    if "field larger than field limit" in str(error).casefold():
        raise TransformationAdapterResourceLimitError(
            "CSV input exceeds the cell size limit."
        ) from error
    raise TransformationAdapterError("CSV input is malformed.") from error


def _normalize_xlsx_archive(content: bytes) -> bytes:
    normalized = BytesIO()
    with (
        ZipFile(BytesIO(content)) as source_archive,
        ZipFile(normalized, "w") as normalized_archive,
    ):
        normalized_archive.comment = source_archive.comment
        for entry in source_archive.infolist():
            normalized_entry = ZipInfo(entry.filename, date_time=(1980, 1, 1, 0, 0, 0))
            normalized_entry.compress_type = entry.compress_type
            normalized_entry.create_system = entry.create_system
            normalized_entry.external_attr = entry.external_attr
            normalized_entry.internal_attr = entry.internal_attr
            normalized_entry.extra = entry.extra
            normalized_entry.comment = entry.comment
            with (
                source_archive.open(entry) as source_file,
                normalized_archive.open(normalized_entry, "w") as normalized_file,
            ):
                if entry.filename == "docProps/core.xml":
                    core_properties = source_file.read()
                    for property_name in (b"created", b"modified"):
                        pattern = (
                            rb"(<dcterms:"
                            + property_name
                            + rb"\b[^>]*>).*?(</dcterms:"
                            + property_name
                            + rb">)"
                        )
                        core_properties, replacements = re.subn(
                            pattern,
                            rb"\g<1>2000-01-01T00:00:00Z\g<2>",
                            core_properties,
                            count=1,
                        )
                        if replacements != 1:
                            raise TransformationAdapterError(
                                "Generated XLSX core properties are incomplete."
                            )
                    normalized_file.write(core_properties)
                else:
                    while chunk := source_file.read(64 * 1024):
                        normalized_file.write(chunk)
    return normalized.getvalue()


def serialize_csv_as_xlsx(request: TransformationInput) -> bytes:
    reader, max_rows, max_columns, max_cells, max_cell_bytes, max_output_bytes = _csv_rows(
        request.payload, request.options
    )
    workbook = Workbook(write_only=True)
    workbook.properties.created = datetime(2000, 1, 1, tzinfo=UTC)
    workbook.properties.modified = datetime(2000, 1, 1, tzinfo=UTC)
    worksheet = workbook.create_sheet("Sheet1")
    row_count = 0
    cell_count = 0
    try:
        with csv_field_size_limit(max_cell_bytes):
            try:
                for row in reader:
                    row_count += 1
                    cell_count += len(row)
                    if row_count > max_rows or len(row) > max_columns or cell_count > max_cells:
                        raise TransformationAdapterResourceLimitError(
                            "CSV input exceeds the configured row or cell limits."
                        )
                    _check_cell_limits(
                        row,
                        max_cell_bytes,
                        max_cell_characters=XLSX_MAX_CELL_CHARACTERS,
                    )
                    safe_cells: list[WriteOnlyCell] = []
                    for value in row:
                        cell = WriteOnlyCell(worksheet, value=value)
                        cell.data_type = "s"
                        safe_cells.append(cell)
                    worksheet.append(safe_cells)
            except csv.Error as error:
                _raise_csv_error(error)

        output = BytesIO()
        workbook.save(output)
        content = _normalize_xlsx_archive(output.getvalue())
    except BaseException:
        with suppress(Exception):
            worksheet.close()
        raise
    finally:
        workbook.close()
    if len(content) > max_output_bytes:
        raise TransformationAdapterResourceLimitError(
            "Generated XLSX exceeds the configured output size limit."
        )
    return content


def serialize_json_as_xlsx(request: TransformationInput) -> bytes:
    options = request.options
    payload = request.payload
    json_as_csv = serialize_json_as_csv(
        payload if isinstance(payload, bytes) else b"",
        encoding=str(options.get("encoding", "utf-8-sig")),
        delimiter=",",
        include_header=True,
        max_input_bytes=_positive_limit(options, "max_input_bytes"),
        max_output_bytes=_positive_limit(options, "max_output_bytes"),
        max_rows=_positive_limit(options, "max_rows"),
        max_columns=_positive_limit(options, "max_columns"),
        max_cells=_positive_limit(options, "max_cells"),
        max_cell_bytes=_positive_limit(options, "max_cell_bytes"),
        max_depth=_positive_limit(options, "max_depth"),
    )
    return serialize_csv_as_xlsx(
        TransformationInput(
            source_format=TransformationFormat.CSV,
            target_format=TransformationFormat.XLSX,
            payload=json_as_csv,
            options={
                "encoding": "utf-8",
                "delimiter": ",",
                "max_rows": _positive_limit(options, "max_rows") + 1,
                "max_columns": _positive_limit(options, "max_columns"),
                "max_cells": _positive_limit(options, "max_cells"),
                "max_cell_bytes": _positive_limit(options, "max_cell_bytes"),
                "max_output_bytes": _positive_limit(options, "max_output_bytes"),
            },
        )
    )


def _xlsx_cell_value(cell: XlsxExtractionCell) -> object:
    if cell.value_type == "formula":
        if cell.cached_value_type is None or cell.cached_value is None:
            return None
        return cell.cached_value
    if cell.value is None:
        raise TransformationAdapterError("A persisted XLSX cell is missing its value.")
    return cell.value


def serialize_xlsx_as_json(request: TransformationInput) -> bytes:
    if not isinstance(request.payload, PersistedWorkbook):
        raise TransformationAdapterError("XLSX input must contain a persisted workbook.")
    max_output_bytes = _positive_limit(request.options, "max_output_bytes")
    workbook = request.payload
    document: dict[str, object] = {
        "creator": workbook.extraction_creator,
        "date_system": workbook.date_system,
        "title": workbook.extraction_title,
        "worksheets": [],
    }
    worksheets: list[dict[str, object]] = []
    for persisted in sorted(
        workbook.worksheets,
        key=lambda item: item.worksheet.ordinal,
    ):
        worksheet = persisted.worksheet
        cells: list[dict[str, object]] = []
        for cell in sorted(
            persisted.cells,
            key=lambda item: (item.row_index, item.column_index),
        ):
            if cell.row_index <= 0 or cell.column_index <= 0:
                raise TransformationAdapterError("A persisted XLSX cell has invalid coordinates.")
            cells.append(
                {
                    "column": cell.column_index,
                    "row": cell.row_index,
                    "value": _xlsx_cell_value(cell),
                }
            )
        worksheets.append(
            {
                "cells": cells,
                "max_column": worksheet.max_column,
                "max_row": worksheet.max_row,
                "min_column": worksheet.min_column,
                "min_row": worksheet.min_row,
                "name": worksheet.name,
                "visibility": worksheet.visibility,
            }
        )
    document["worksheets"] = worksheets
    encoder = json.JSONEncoder(
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    fragments: list[str] = []
    size = 0
    try:
        for fragment in encoder.iterencode(document):
            size += len(fragment.encode("utf-8"))
            if size > max_output_bytes:
                raise TransformationAdapterResourceLimitError(
                    "Generated JSON exceeds the configured output size limit."
                )
            fragments.append(fragment)
    except TransformationAdapterResourceLimitError:
        raise
    except (TypeError, UnicodeError, ValueError) as error:
        raise TransformationAdapterError(
            "Persisted workbook data cannot be encoded as JSON."
        ) from error
    return "".join(fragments).encode("utf-8")


def _html_document(content: str) -> bytes:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Transformed file</title><style>body{font-family:system-ui,sans-serif;"
        "margin:2rem;color:#1f2937}table{border-collapse:collapse}th,td{border:1px solid "
        "#cbd5e1;padding:.4rem .6rem;text-align:left;white-space:pre-wrap}pre{white-space:pre-wrap;"
        "overflow-wrap:anywhere}</style></head><body>"
        f"{content}</body></html>"
    ).encode()


def _append_bounded(parts: list[str], fragment: str, size: int, maximum: int) -> int:
    next_size = size + len(fragment.encode("utf-8"))
    if next_size > maximum:
        raise TransformationAdapterResourceLimitError(
            "Generated HTML exceeds the configured output size limit."
        )
    parts.append(fragment)
    return next_size


def serialize_csv_as_html(request: TransformationInput) -> bytes:
    reader, max_rows, max_columns, max_cells, max_cell_bytes, max_output_bytes = _csv_rows(
        request.payload, request.options
    )
    has_header = request.options.get("has_header", True)
    if not isinstance(has_header, bool):
        raise TransformationAdapterError("CSV header option must be a boolean.")
    parts: list[str] = ["<main><h1>Transformed CSV</h1><table>"]
    size = sum(len(part.encode("utf-8")) for part in parts)
    row_count = 0
    cell_count = 0
    with csv_field_size_limit(max_cell_bytes):
        try:
            for row in reader:
                row_count += 1
                cell_count += len(row)
                if row_count > max_rows or len(row) > max_columns or cell_count > max_cells:
                    raise TransformationAdapterResourceLimitError(
                        "CSV input exceeds the configured row or cell limits."
                    )
                _check_cell_limits(row, max_cell_bytes)
                tag = "th" if has_header and row_count == 1 else "td"
                _append_bounded(parts, "<tr>", size, max_output_bytes)
                size += 4
                for value in row:
                    fragment = f"<{tag}>{html.escape(value, quote=True)}</{tag}>"
                    size = _append_bounded(parts, fragment, size, max_output_bytes)
                size = _append_bounded(parts, "</tr>", size, max_output_bytes)
        except csv.Error as error:
            _raise_csv_error(error)
    parts.append("</table></main>")
    body = "".join(parts)
    output = _html_document(body)
    if len(output) > max_output_bytes:
        raise TransformationAdapterResourceLimitError(
            "Generated HTML exceeds the configured output size limit."
        )
    return output


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TransformationAdapterError("JSON objects must not contain duplicate keys.")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise TransformationAdapterError(f"JSON contains unsupported numeric value {value}.")


def _validate_json_depth(value: object, max_depth: int) -> None:
    pending: list[tuple[object, int]] = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > max_depth:
            raise TransformationAdapterResourceLimitError(
                "JSON input exceeds the configured nesting depth."
            )
        if isinstance(current, dict):
            for key in current:
                try:
                    key.encode("utf-8")
                except UnicodeEncodeError as error:
                    raise TransformationAdapterError(
                        "JSON contains invalid Unicode text."
                    ) from error
            pending.extend((child, depth + 1) for child in current.values())
        elif isinstance(current, list):
            pending.extend((child, depth + 1) for child in current)
        elif isinstance(current, str):
            try:
                current.encode("utf-8")
            except UnicodeEncodeError as error:
                raise TransformationAdapterError("JSON contains invalid Unicode text.") from error


def serialize_json_as_html(request: TransformationInput) -> bytes:
    payload = request.payload
    if not isinstance(payload, bytes):
        raise TransformationAdapterError("JSON input must be bytes.")
    max_input_bytes = _positive_limit(request.options, "max_input_bytes")
    max_output_bytes = _positive_limit(request.options, "max_output_bytes")
    max_depth = _positive_limit(request.options, "max_depth")
    if len(payload) > max_input_bytes:
        raise TransformationAdapterResourceLimitError(
            "JSON input exceeds the configured size limit."
        )
    encoding = request.options.get("encoding", "utf-8-sig")
    if encoding not in {"utf-8", "utf-8-sig"}:
        raise TransformationAdapterError("JSON encoding must be UTF-8 or UTF-8 with a BOM.")
    try:
        value = json.loads(
            payload.decode(encoding, errors="strict"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
        _validate_json_depth(value, max_depth)
    except TransformationAdapterError:
        raise
    except (UnicodeError, ValueError, RecursionError) as error:
        raise TransformationAdapterError("JSON input is malformed.") from error
    parts = ["<main><h1>Transformed JSON</h1><pre>"]
    size = len(parts[0].encode("utf-8"))
    encoder = json.JSONEncoder(
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
        sort_keys=True,
    )
    try:
        for fragment in encoder.iterencode(value):
            for start in range(0, len(fragment), 4096):
                escaped = html.escape(fragment[start : start + 4096], quote=True)
                size = _append_bounded(parts, escaped, size, max_output_bytes)
        parts.append("</pre></main>")
        output = _html_document("".join(parts))
    except TransformationAdapterResourceLimitError:
        raise
    except (UnicodeError, ValueError, RecursionError) as error:
        raise TransformationAdapterError("JSON input is malformed.") from error
    if len(output) > max_output_bytes:
        raise TransformationAdapterResourceLimitError(
            "Generated HTML exceeds the configured output size limit."
        )
    return output


ADDITIONAL_TRANSFORMATION_DEFINITIONS = (
    TransformationDefinition(
        identifier=CSV_TO_XLSX_TRANSFORMATION_ID,
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.XLSX,
        output_extension=".xlsx",
        output_media_type=XLSX_MEDIA_TYPE,
        handler=serialize_csv_as_xlsx,
    ),
    TransformationDefinition(
        identifier=JSON_TO_XLSX_TRANSFORMATION_ID,
        source_format=TransformationFormat.JSON,
        target_format=TransformationFormat.XLSX,
        output_extension=".xlsx",
        output_media_type=XLSX_MEDIA_TYPE,
        handler=serialize_json_as_xlsx,
    ),
    TransformationDefinition(
        identifier=XLSX_TO_JSON_TRANSFORMATION_ID,
        source_format=TransformationFormat.XLSX,
        target_format=TransformationFormat.JSON,
        output_extension=".json",
        output_media_type="application/json",
        handler=serialize_xlsx_as_json,
    ),
    TransformationDefinition(
        identifier=JSON_TO_HTML_TRANSFORMATION_ID,
        source_format=TransformationFormat.JSON,
        target_format=TransformationFormat.HTML,
        output_extension=".html",
        output_media_type="text/html",
        handler=serialize_json_as_html,
    ),
    TransformationDefinition(
        identifier=CSV_TO_HTML_TRANSFORMATION_ID,
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.HTML,
        output_extension=".html",
        output_media_type="text/html",
        handler=serialize_csv_as_html,
    ),
)
