from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.services.csv_extraction import (
    CsvExtractionNotFoundError,
    CsvExtractionNotReadyError,
    get_csv_extraction_page,
)


def build_records(
    status: ProcessingOperationStatus,
    row_count: int,
) -> tuple[UUID, CsvExtraction, list[CsvExtractionRow], ProcessingOperation]:
    file_asset_id = uuid4()
    operation = ProcessingOperation(
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.CSV_EXTRACTION,
        status=status,
    )
    extraction = CsvExtraction(
        file_asset_id=file_asset_id,
        processing_operation_id=operation.id,
        encoding="utf-8",
        delimiter=",",
        row_count=row_count,
        column_count=1,
    )
    rows = [
        CsvExtractionRow(
            extraction_id=extraction.id,
            sequence_number=sequence_number,
            cells=[f"row-{sequence_number}"],
        )
        for sequence_number in range(1, row_count + 1)
    ]
    return file_asset_id, extraction, rows, operation


def build_session(records: list[tuple[object, object, object]]) -> Mock:
    session = Mock()
    session.execute = AsyncMock(return_value=Mock(all=Mock(return_value=records)))
    return session


@pytest.mark.asyncio
async def test_csv_extraction_page_uses_exclusive_cursor_and_detects_next_page() -> None:
    file_asset_id, extraction, rows, operation = build_records(
        ProcessingOperationStatus.COMPLETED,
        3,
    )
    session = build_session([(operation, extraction, row) for row in rows])

    page = await get_csv_extraction_page(session, file_asset_id, limit=2, after_sequence=0)

    assert page.extraction is extraction
    assert [row.sequence_number for row in page.rows] == [1, 2]
    assert page.next_after_sequence == 2
    statement = session.execute.await_args.args[0]
    assert statement._limit_clause.value == 3


@pytest.mark.asyncio
async def test_csv_extraction_page_preserves_empty_results_and_has_no_cursor() -> None:
    file_asset_id, extraction, _, operation = build_records(
        ProcessingOperationStatus.COMPLETED,
        0,
    )
    session = build_session([(operation, extraction, None)])

    page = await get_csv_extraction_page(session, file_asset_id, limit=10, after_sequence=0)

    assert page.rows == ()
    assert page.next_after_sequence is None


@pytest.mark.asyncio
async def test_csv_extraction_page_does_not_expose_rows_before_completion() -> None:
    file_asset_id, extraction, rows, operation = build_records(
        ProcessingOperationStatus.PENDING,
        1,
    )
    session = build_session([(operation, extraction, rows[0])])

    with pytest.raises(CsvExtractionNotReadyError):
        await get_csv_extraction_page(session, file_asset_id, limit=10, after_sequence=0)


@pytest.mark.asyncio
async def test_csv_extraction_page_reports_missing_operation() -> None:
    session = build_session([])

    with pytest.raises(CsvExtractionNotFoundError):
        await get_csv_extraction_page(session, uuid4(), limit=10, after_sequence=0)
