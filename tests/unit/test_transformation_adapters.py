import json
from io import BytesIO
from uuid import uuid4

import pytest
from backend.app.models.xlsx_extraction import XlsxExtractionCell, XlsxExtractionWorksheet
from backend.app.services.transformation_adapters import (
    CSV_TO_HTML_TRANSFORMATION_ID,
    CSV_TO_XLSX_TRANSFORMATION_ID,
    JSON_TO_HTML_TRANSFORMATION_ID,
    JSON_TO_XLSX_TRANSFORMATION_ID,
    XLSX_TO_JSON_TRANSFORMATION_ID,
    PersistedWorkbook,
    PersistedWorksheet,
    TransformationAdapterError,
    TransformationAdapterResourceLimitError,
    serialize_csv_as_html,
    serialize_csv_as_xlsx,
    serialize_json_as_html,
    serialize_json_as_xlsx,
    serialize_xlsx_as_json,
)
from backend.app.services.transformation_engine import TransformationFormat, TransformationInput
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY
from openpyxl import load_workbook


def csv_options(**overrides: object) -> dict[str, object]:
    return {
        "encoding": "utf-8",
        "delimiter": ",",
        "has_header": True,
        "max_rows": 10,
        "max_columns": 10,
        "max_cells": 100,
        "max_cell_bytes": 1024,
        "max_output_bytes": 100_000,
        **overrides,
    }


def json_options(**overrides: object) -> dict[str, object]:
    return {
        "encoding": "utf-8",
        "max_input_bytes": 10_000,
        "max_output_bytes": 100_000,
        "max_rows": 10,
        "max_columns": 10,
        "max_cells": 100,
        "max_cell_bytes": 1024,
        "max_depth": 10,
        **overrides,
    }


def request(
    source: TransformationFormat,
    target: TransformationFormat,
    payload: object,
    options: dict[str, object],
) -> TransformationInput:
    return TransformationInput(
        source_format=source,
        target_format=target,
        payload=payload,
        options=options,
    )


def test_registry_discovers_complete_declared_transformation_matrix() -> None:
    assert {
        (item.source_format.value, item.target_format.value)
        for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
    } == {
        ("xlsx", "csv"),
        ("csv", "json"),
        ("json", "csv"),
        ("csv", "xlsx"),
        ("json", "xlsx"),
        ("xlsx", "json"),
        ("json", "html"),
        ("csv", "html"),
    }


def test_csv_to_xlsx_preserves_text_and_never_creates_formula_cells() -> None:
    content = serialize_csv_as_xlsx(
        request(
            TransformationFormat.CSV,
            TransformationFormat.XLSX,
            b"name,value\n=1+1,hello\n",
            csv_options(),
        )
    )

    workbook = load_workbook(BytesIO(content), data_only=False, read_only=False)
    worksheet = workbook.active
    assert worksheet is not None
    assert worksheet["A2"].value == "=1+1"
    assert worksheet["A2"].data_type == "s"
    assert worksheet["B2"].value == "hello"
    workbook.close()


def test_csv_to_xlsx_accepts_empty_input_and_rejects_malformed_or_oversized_input() -> None:
    empty = serialize_csv_as_xlsx(
        request(
            TransformationFormat.CSV,
            TransformationFormat.XLSX,
            b"",
            csv_options(),
        )
    )
    empty_workbook = load_workbook(BytesIO(empty), read_only=True)
    assert empty_workbook.active is not None
    assert empty_workbook.active.max_row is None
    empty_workbook.close()

    with pytest.raises(TransformationAdapterError):
        serialize_csv_as_xlsx(
            request(
                TransformationFormat.CSV,
                TransformationFormat.XLSX,
                b'"unterminated',
                csv_options(),
            )
        )
    with pytest.raises(TransformationAdapterResourceLimitError):
        serialize_csv_as_xlsx(
            request(
                TransformationFormat.CSV,
                TransformationFormat.XLSX,
                b"a,b\n1,2\n",
                csv_options(max_rows=1),
            )
        )


def test_xlsx_adapters_enforce_the_spreadsheet_cell_character_limit() -> None:
    cell = "a" * 150_000
    with pytest.raises(TransformationAdapterResourceLimitError):
        serialize_csv_as_xlsx(
            request(
                TransformationFormat.CSV,
                TransformationFormat.XLSX,
                (cell + "too").encode("utf-8"),
                csv_options(max_cell_bytes=150_000),
            )
        )

    html_content = serialize_csv_as_html(
        request(
            TransformationFormat.CSV,
            TransformationFormat.HTML,
            cell.encode("utf-8"),
            csv_options(max_cell_bytes=150_000, max_output_bytes=500_000),
        )
    )
    assert cell.encode("utf-8") in html_content


def test_json_to_xlsx_is_deterministic_and_preserves_values_as_text() -> None:
    options = json_options()
    first = serialize_json_as_xlsx(
        request(
            TransformationFormat.JSON,
            TransformationFormat.XLSX,
            b'[{"name":"=1+1","count":2}]',
            options,
        )
    )
    second = serialize_json_as_xlsx(
        request(
            TransformationFormat.JSON,
            TransformationFormat.XLSX,
            b'[{"name":"=1+1","count":2}]',
            options,
        )
    )
    workbook = load_workbook(BytesIO(first), data_only=False)
    worksheet = workbook.active
    assert worksheet is not None
    assert worksheet["A2"].value == "'=1+1"
    assert worksheet["A2"].data_type == "s"
    assert first == second
    workbook.close()


def test_xlsx_to_json_preserves_sparse_coordinates_and_cached_values_only() -> None:
    worksheet = XlsxExtractionWorksheet(
        id=uuid4(),
        extraction_id=uuid4(),
        ordinal=0,
        name="Data",
        visibility="visible",
        min_row=1,
        max_row=3,
        min_column=1,
        max_column=2,
    )
    cells = [
        XlsxExtractionCell(
            id=uuid4(),
            worksheet_id=worksheet.id,
            row_index=1,
            column_index=1,
            coordinate="A1",
            value_type="string",
            value="value",
            formula=None,
            cached_value_type=None,
            cached_value=None,
        ),
        XlsxExtractionCell(
            id=uuid4(),
            worksheet_id=worksheet.id,
            row_index=3,
            column_index=2,
            coordinate="B3",
            value_type="formula",
            value=None,
            formula="=HYPERLINK(\"bad\",\"click\")",
            cached_value_type="string",
            cached_value="cached",
        ),
    ]
    workbook = PersistedWorkbook(
        extraction_title="Demo",
        extraction_creator="User",
        date_system="1900",
        worksheets=[PersistedWorksheet(worksheet=worksheet, cells=cells)],
    )

    encoded = serialize_xlsx_as_json(
        request(
            TransformationFormat.XLSX,
            TransformationFormat.JSON,
            workbook,
            {"max_output_bytes": 10_000},
        )
    )
    value = json.loads(encoded)
    assert value["worksheets"][0]["cells"] == [
        {"column": 1, "row": 1, "value": "value"},
        {"column": 2, "row": 3, "value": "cached"},
    ]
    assert "HYPERLINK" not in encoded.decode("utf-8")


def test_json_to_html_escapes_markup_and_rejects_invalid_json_and_depth() -> None:
    output = serialize_json_as_html(
        request(
            TransformationFormat.JSON,
            TransformationFormat.HTML,
            b'{"tag":"<script>alert(1)</script>"}',
            json_options(),
        )
    ).decode("utf-8")
    assert "&lt;script&gt;" in output
    assert "<script>" not in output
    assert "Content-Security-Policy" in output

    with pytest.raises(TransformationAdapterError):
        serialize_json_as_html(
            request(
                TransformationFormat.JSON,
                TransformationFormat.HTML,
                b'{"duplicate":1,"duplicate":2}',
                json_options(),
            )
        )
    with pytest.raises(TransformationAdapterResourceLimitError):
        serialize_json_as_html(
            request(
                TransformationFormat.JSON,
                TransformationFormat.HTML,
                b'{"a":{"b":1}}',
                json_options(max_depth=2),
            )
        )


def test_xlsx_to_json_output_size_is_bounded() -> None:
    worksheet = XlsxExtractionWorksheet(
        id=uuid4(),
        extraction_id=uuid4(),
        ordinal=0,
        name="Data",
        visibility="visible",
        min_row=1,
        max_row=1,
        min_column=1,
        max_column=1,
    )
    cell = XlsxExtractionCell(
        id=uuid4(),
        worksheet_id=worksheet.id,
        row_index=1,
        column_index=1,
        coordinate="A1",
        value_type="string",
        value="large value",
        formula=None,
        cached_value_type=None,
        cached_value=None,
    )
    workbook = PersistedWorkbook(
        extraction_title=None,
        extraction_creator=None,
        date_system="1900",
        worksheets=[PersistedWorksheet(worksheet=worksheet, cells=[cell])],
    )

    with pytest.raises(TransformationAdapterResourceLimitError):
        serialize_xlsx_as_json(
            request(
                TransformationFormat.XLSX,
                TransformationFormat.JSON,
                workbook,
                {"max_output_bytes": 10},
            )
        )


def test_csv_to_html_escapes_cells_handles_empty_input_and_enforces_limits() -> None:
    output = serialize_csv_as_html(
        request(
            TransformationFormat.CSV,
            TransformationFormat.HTML,
            b"label,value\n<script>,hello\n",
            csv_options(),
        )
    ).decode("utf-8")
    assert "&lt;script&gt;" in output
    assert "<script>" not in output
    assert "<th>label</th>" in output
    assert serialize_csv_as_html(
        request(
            TransformationFormat.CSV,
            TransformationFormat.HTML,
            b"",
            csv_options(),
        )
    ).endswith(b"</html>")
    with pytest.raises(TransformationAdapterResourceLimitError):
        serialize_csv_as_html(
            request(
                TransformationFormat.CSV,
                TransformationFormat.HTML,
                b"a,b\n1,2\n",
                csv_options(max_output_bytes=100),
            )
        )


@pytest.mark.parametrize(
    ("identifier", "source", "target"),
    [
        (CSV_TO_XLSX_TRANSFORMATION_ID, "csv", "xlsx"),
        (JSON_TO_XLSX_TRANSFORMATION_ID, "json", "xlsx"),
        (XLSX_TO_JSON_TRANSFORMATION_ID, "xlsx", "json"),
        (JSON_TO_HTML_TRANSFORMATION_ID, "json", "html"),
        (CSV_TO_HTML_TRANSFORMATION_ID, "csv", "html"),
    ],
)
def test_each_added_adapter_is_registered(identifier: str, source: str, target: str) -> None:
    assert any(
        item.identifier == identifier
        and item.source_format.value == source
        and item.target_format.value == target
        for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
    )