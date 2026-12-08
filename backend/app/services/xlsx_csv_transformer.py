import csv
import unicodedata
from dataclasses import dataclass
from io import StringIO
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.processing_claim import ProcessingClaim


class XlsxCsvTransformationError(RuntimeError):
    """Base exception for persisted worksheet transformation failures."""


class XlsxCsvTransformationIntegrityError(XlsxCsvTransformationError):
    """Raised when a transformation request or worksheet is inconsistent."""


class XlsxCsvTransformationResourceLimitError(XlsxCsvTransformationError):
    """Raised when generated CSV output exceeds its configured size limit."""


@dataclass(frozen=True, slots=True)
class XlsxCsvTransformationResult:
    """Serialized CSV bytes associated with a persisted transformation request."""

    transformation_id: UUID
    csv_bytes: bytes


def _is_formula_injection_candidate(value: str) -> bool:
    for character in value:
        if character.isspace() or unicodedata.category(character) in {"Cc", "Cf"}:
            continue
        return character in "=+-@"
    return False


def _format_cell_value(value_type: str, value: object) -> str:
    if value_type == "boolean":
        if not isinstance(value, bool):
            raise XlsxCsvTransformationIntegrityError(
                "A persisted boolean cell has an invalid value."
            )
        return "TRUE" if value else "FALSE"

    if value_type not in {"string", "number", "error", "date", "datetime", "time"}:
        raise XlsxCsvTransformationIntegrityError("A persisted cell has an unsupported value type.")
    if not isinstance(value, str):
        raise XlsxCsvTransformationIntegrityError(
            "A persisted textual cell value has an invalid representation."
        )

    if value_type in {"string", "error", "date", "datetime", "time"} and (
        _is_formula_injection_candidate(value)
    ):
        return f"'{value}"
    return value


def _cell_csv_value(cell: XlsxExtractionCell) -> str:
    if cell.value_type == "formula":
        if cell.cached_value_type is None or cell.cached_value is None:
            return ""
        return _format_cell_value(cell.cached_value_type, cell.cached_value)

    if cell.value is None:
        raise XlsxCsvTransformationIntegrityError(
            "A persisted non-formula cell is missing its value."
        )
    return _format_cell_value(cell.value_type, cell.value)


def serialize_xlsx_worksheet_as_csv(
    worksheet: XlsxExtractionWorksheet,
    cells: list[XlsxExtractionCell],
    *,
    max_output_bytes: int,
) -> bytes:
    """Serialize persisted worksheet cells within their observed bounds as UTF-8 CSV."""

    bounds = (
        worksheet.min_row,
        worksheet.max_row,
        worksheet.min_column,
        worksheet.max_column,
    )
    if all(bound is None for bound in bounds):
        if cells:
            raise XlsxCsvTransformationIntegrityError(
                "An empty worksheet unexpectedly contains persisted cells."
            )
        return b""
    if any(bound is None for bound in bounds):
        raise XlsxCsvTransformationIntegrityError("Persisted worksheet bounds are incomplete.")

    min_row, max_row, min_column, max_column = bounds
    assert min_row is not None
    assert max_row is not None
    assert min_column is not None
    assert max_column is not None
    if min_row <= 0 or max_row < min_row or min_column <= 0 or max_column < min_column:
        raise XlsxCsvTransformationIntegrityError("Persisted worksheet bounds are inconsistent.")

    row_count = max_row - min_row + 1
    column_count = max_column - min_column + 1
    minimum_size = row_count * (column_count + 1)
    if minimum_size > max_output_bytes:
        raise XlsxCsvTransformationResourceLimitError(
            "The generated CSV exceeds the configured output size limit."
        )

    cells_by_coordinate: dict[tuple[int, int], XlsxExtractionCell] = {}
    for cell in cells:
        coordinate = (cell.row_index, cell.column_index)
        if not (
            min_row <= cell.row_index <= max_row and min_column <= cell.column_index <= max_column
        ):
            raise XlsxCsvTransformationIntegrityError(
                "A persisted cell falls outside the worksheet bounds."
            )
        cells_by_coordinate[coordinate] = cell

    output_rows: list[bytes] = []
    output_size = 0
    row_buffer = StringIO(newline="")
    csv_writer = csv.writer(
        row_buffer,
        dialect="excel",
        lineterminator="\r\n",
        quoting=csv.QUOTE_MINIMAL,
    )
    for row_index in range(min_row, max_row + 1):
        row = [
            _cell_csv_value(cells_by_coordinate[(row_index, column_index)])
            if (row_index, column_index) in cells_by_coordinate
            else ""
            for column_index in range(min_column, max_column + 1)
        ]
        row_buffer.seek(0)
        row_buffer.truncate(0)
        csv_writer.writerow(row)
        encoded_row = row_buffer.getvalue().encode("utf-8")
        output_size += len(encoded_row)
        if output_size > max_output_bytes:
            raise XlsxCsvTransformationResourceLimitError(
                "The generated CSV exceeds the configured output size limit."
            )
        output_rows.append(encoded_row)

    return b"".join(output_rows)


async def transform_persisted_xlsx_worksheet(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    max_output_bytes: int,
) -> XlsxCsvTransformationResult:
    """Load a claimed transformation's persisted worksheet and serialize its cells."""

    if session.in_transaction():
        raise RuntimeError(
            "XLSX CSV transformation loading requires a session without an active transaction."
        )

    async with session.begin():
        source_asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == claim.file_asset_id)
        )
        if source_asset is None or source_asset.status != FileAssetStatus.AVAILABLE:
            raise XlsxCsvTransformationIntegrityError(
                "The source file asset is missing or unavailable."
            )

        record = await session.execute(
            select(XlsxCsvTransformation, XlsxExtractionWorksheet)
            .join(
                XlsxExtractionWorksheet,
                XlsxExtractionWorksheet.id == XlsxCsvTransformation.worksheet_id,
            )
            .join(
                XlsxExtraction,
                XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id,
            )
            .where(
                XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
                XlsxExtraction.file_asset_id == claim.file_asset_id,
            )
        )
        transformation_and_worksheet = record.one_or_none()
        if transformation_and_worksheet is None:
            raise XlsxCsvTransformationIntegrityError(
                "The claimed operation has no source-owned worksheet transformation."
            )

        transformation, worksheet = transformation_and_worksheet
        cells = list(
            await session.scalars(
                select(XlsxExtractionCell)
                .where(XlsxExtractionCell.worksheet_id == worksheet.id)
                .order_by(
                    XlsxExtractionCell.row_index,
                    XlsxExtractionCell.column_index,
                )
            )
        )
        transformation_id = transformation.id
        csv_bytes = serialize_xlsx_worksheet_as_csv(
            worksheet,
            cells,
            max_output_bytes=max_output_bytes,
        )

    return XlsxCsvTransformationResult(
        transformation_id=transformation_id,
        csv_bytes=csv_bytes,
    )
