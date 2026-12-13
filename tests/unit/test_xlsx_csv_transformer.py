from csv import reader
from io import StringIO
from uuid import uuid4

import pytest
from backend.app.models.xlsx_extraction import XlsxExtractionCell, XlsxExtractionWorksheet
from backend.app.services.transformation_engine import TransformationInput
from backend.app.services.xlsx_csv_transformer import (
    XLSX_CSV_TRANSFORMATION_REGISTRY,
    XLSX_TO_CSV_TRANSFORMATION_ID,
    PersistedXlsxWorksheet,
    XlsxCsvTransformationIntegrityError,
    XlsxCsvTransformationResourceLimitError,
    serialize_xlsx_worksheet_as_csv,
)


def build_worksheet(
    *,
    min_row: int | None = 1,
    max_row: int | None = 1,
    min_column: int | None = 1,
    max_column: int | None = 1,
) -> XlsxExtractionWorksheet:
    return XlsxExtractionWorksheet(
        id=uuid4(),
        extraction_id=uuid4(),
        ordinal=0,
        name="Sheet1",
        visibility="visible",
        min_row=min_row,
        max_row=max_row,
        min_column=min_column,
        max_column=max_column,
    )


def build_cell(
    worksheet: XlsxExtractionWorksheet,
    *,
    row: int,
    column: int,
    value_type: str,
    value: object = None,
    formula: str | None = None,
    cached_value_type: str | None = None,
    cached_value: object = None,
) -> XlsxExtractionCell:
    return XlsxExtractionCell(
        id=uuid4(),
        worksheet_id=worksheet.id,
        row_index=row,
        column_index=column,
        coordinate=f"R{row}C{column}",
        value_type=value_type,
        value=value,
        formula=formula,
        cached_value_type=cached_value_type,
        cached_value=cached_value,
    )


def read_csv_rows(csv_bytes: bytes) -> list[list[str]]:
    return list(reader(StringIO(csv_bytes.decode("utf-8"), newline="")))


def test_serialization_preserves_bounds_quotes_types_and_formula_cache() -> None:
    worksheet = build_worksheet(max_row=3, max_column=3)
    cells = [
        build_cell(
            worksheet,
            row=3,
            column=3,
            value_type="formula",
            formula="=NOW()",
        ),
        build_cell(
            worksheet,
            row=2,
            column=2,
            value_type="formula",
            formula="=CONCAT(1,2)",
            cached_value_type="string",
            cached_value="=@SUM(A1:A2)",
        ),
        build_cell(
            worksheet,
            row=1,
            column=3,
            value_type="number",
            value="-7.25",
        ),
        build_cell(
            worksheet,
            row=1,
            column=1,
            value_type="string",
            value='hello, "world"\r\nnext',
        ),
    ]

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        cells,
        max_output_bytes=1024,
    )

    assert csv_bytes == (b'"hello, ""world""\r\nnext",,-7.25\r\n,\'=@SUM(A1:A2),\r\n,,\r\n')
    assert read_csv_rows(csv_bytes) == [
        ['hello, "world"\r\nnext', "", "-7.25"],
        ["", "'=@SUM(A1:A2)", ""],
        ["", "", ""],
    ]


@pytest.mark.parametrize(
    "value",
    ["=SUM(A1:A2)", " +cmd", "\t-1+2", "\x00@SUM(A1:A2)", "\u200b=1+1"],
)
def test_formula_injection_prefixes_text_after_whitespace_or_controls(value: str) -> None:
    worksheet = build_worksheet()
    cell = build_cell(worksheet, row=1, column=1, value_type="string", value=value)

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        [cell],
        max_output_bytes=1024,
    )

    assert read_csv_rows(csv_bytes) == [[f"'{value}"]]


def test_formula_injection_prefixes_direct_error_cell() -> None:
    worksheet = build_worksheet()
    cell = build_cell(worksheet, row=1, column=1, value_type="error", value="=1+1")

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        [cell],
        max_output_bytes=1024,
    )

    assert read_csv_rows(csv_bytes) == [["'=1+1"]]


def test_formula_injection_prefixes_cached_formula_error_value() -> None:
    worksheet = build_worksheet()
    cell = build_cell(
        worksheet,
        row=1,
        column=1,
        value_type="formula",
        formula="=NA()",
        cached_value_type="error",
        cached_value=" +cmd",
    )

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        [cell],
        max_output_bytes=1024,
    )

    assert read_csv_rows(csv_bytes) == [["' +cmd"]]


def test_numeric_negative_is_not_formula_injection_escaped() -> None:
    worksheet = build_worksheet()
    cell = build_cell(worksheet, row=1, column=1, value_type="number", value="-12.5")

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        [cell],
        max_output_bytes=1024,
    )

    assert csv_bytes == b"-12.5\r\n"


def test_numbers_booleans_and_iso_dates_use_deterministic_text() -> None:
    worksheet = build_worksheet(max_column=4)
    cells = [
        build_cell(worksheet, row=1, column=1, value_type="number", value="-12.5"),
        build_cell(worksheet, row=1, column=2, value_type="boolean", value=True),
        build_cell(worksheet, row=1, column=3, value_type="date", value="2024-02-03"),
        build_cell(worksheet, row=1, column=4, value_type="time", value="12:34:56"),
    ]

    csv_bytes = serialize_xlsx_worksheet_as_csv(
        worksheet,
        cells,
        max_output_bytes=1024,
    )

    assert csv_bytes == b"-12.5,TRUE,2024-02-03,12:34:56\r\n"


def test_empty_worksheet_has_empty_output() -> None:
    worksheet = build_worksheet(
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )

    assert serialize_xlsx_worksheet_as_csv(worksheet, [], max_output_bytes=1024) == b""


def test_expanded_sparse_bounds_respect_output_size_limit() -> None:
    worksheet = build_worksheet(max_row=100, max_column=100)

    with pytest.raises(XlsxCsvTransformationResourceLimitError):
        serialize_xlsx_worksheet_as_csv(worksheet, [], max_output_bytes=1024)


def test_cell_outside_persisted_bounds_is_rejected() -> None:
    worksheet = build_worksheet()
    cell = build_cell(worksheet, row=2, column=1, value_type="string", value="outside")

    with pytest.raises(XlsxCsvTransformationIntegrityError):
        serialize_xlsx_worksheet_as_csv(worksheet, [cell], max_output_bytes=1024)


def test_registered_xlsx_csv_transformation_uses_existing_serializer() -> None:
    worksheet = build_worksheet()
    cell = build_cell(worksheet, row=1, column=1, value_type="string", value="=SUM(A1:A2)")
    expected = serialize_xlsx_worksheet_as_csv(worksheet, [cell], max_output_bytes=1024)
    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format="xlsx",
        target_format="csv",
        transformation_id=XLSX_TO_CSV_TRANSFORMATION_ID,
    )

    result = XLSX_CSV_TRANSFORMATION_REGISTRY.execute(
        plan,
        TransformationInput(
            source_format="xlsx",
            target_format="csv",
            payload=PersistedXlsxWorksheet(worksheet=worksheet, cells=[cell]),
            options={"max_output_bytes": 1024},
            provenance={
                "source_file_asset_id": "source-1",
                "source_worksheet_id": str(worksheet.id),
            },
        ),
    )

    assert result.content == expected == b"'=SUM(A1:A2)\r\n"
    assert result.output_media_type == "text/csv"
    assert result.output_extension == ".csv"
    assert result.provenance["source_file_asset_id"] == "source-1"
    assert result.provenance["source_worksheet_id"] == str(worksheet.id)
