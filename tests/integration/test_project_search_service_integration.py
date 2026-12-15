from uuid import UUID, uuid4

import pytest
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.project_search import search_project_content
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _asset(project_id: UUID, file_format: str) -> FileAsset:
    asset_id = uuid4()
    return FileAsset(
        id=asset_id,
        project_id=project_id,
        original_filename=f"search-{asset_id}.{file_format}",
        size_bytes=1,
        sha256=asset_id.hex * 2,
        storage_key=asset_id.hex,
        status=FileAssetStatus.AVAILABLE,
    )


async def _seed_project_search_data(
    session: AsyncSession,
) -> tuple[Project, dict[str, FileAsset]]:
    workspace = Workspace(name=f"Search workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Search project {uuid4()}",
        status=ProjectStatus.ACTIVE,
    )
    session.add(project)
    await session.flush()

    assets = {
        file_format: _asset(project.id, file_format)
        for file_format in ("pdf", "docx", "xlsx", "csv")
    }
    session.add_all(assets.values())
    await session.flush()

    pdf_extraction = PdfExtraction(file_asset_id=assets["pdf"].id, page_count=3)
    docx_extraction = DocxExtraction(file_asset_id=assets["docx"].id)
    xlsx_extraction = XlsxExtraction(file_asset_id=assets["xlsx"].id, date_system="1900")
    csv_operation = ProcessingOperation(
        file_asset_id=assets["csv"].id,
        operation_type=ProcessingOperationType.CSV_EXTRACTION,
        status=ProcessingOperationStatus.COMPLETED,
    )
    session.add_all([pdf_extraction, docx_extraction, xlsx_extraction, csv_operation])
    await session.flush()

    worksheet = XlsxExtractionWorksheet(
        extraction_id=xlsx_extraction.id,
        ordinal=0,
        name="Search Data",
        visibility="visible",
    )
    csv_extraction = CsvExtraction(
        file_asset_id=assets["csv"].id,
        processing_operation_id=csv_operation.id,
        encoding="utf-8",
        delimiter=",",
        row_count=1,
        column_count=1,
    )
    session.add_all(
        [
            PdfExtractionPage(
                extraction_id=pdf_extraction.id,
                page_number=3,
                text="A nebula quartz phrase from a PDF page.",
            ),
            DocxExtractionBlock(
                extraction_id=docx_extraction.id,
                sequence_number=4,
                block_type="table",
                text="Table contents follow.",
                table_data=[["nebula quartz"]],
            ),
            worksheet,
            csv_extraction,
        ]
    )
    await session.flush()
    session.add_all(
        [
            XlsxExtractionCell(
                worksheet_id=worksheet.id,
                row_index=1,
                column_index=1,
                coordinate="A1",
                value_type="string",
                value="nebula quartz",
            ),
            XlsxExtractionCell(
                worksheet_id=worksheet.id,
                row_index=2,
                column_index=1,
                coordinate="A2",
                value_type="formula",
                formula="=formula-search-token",
                cached_value_type="string",
                cached_value="cached-search-token",
            ),
            CsvExtractionRow(
                extraction_id=csv_extraction.id,
                sequence_number=8,
                cells=["nebula quartz"],
            ),
        ]
    )
    await session.flush()
    return project, assets


@pytest.mark.asyncio
async def test_project_search_finds_all_formats_and_applies_format_filter(
    db_session: AsyncSession,
) -> None:
    project, assets = await _seed_project_search_data(db_session)

    results = await search_project_content(db_session, project.id, '"nebula quartz"')

    assert {result.format for result in results} == {"pdf", "docx", "xlsx", "csv"}
    results_by_format = {result.format: result for result in results}
    assert results_by_format["pdf"].file_id == assets["pdf"].id
    assert results_by_format["pdf"].location == "Page 3"
    assert results_by_format["docx"].location == "Block 4 (table)"
    assert results_by_format["xlsx"].location == "Worksheet Search Data, cell A1"
    assert results_by_format["csv"].location == "Row 8"
    assert all("nebula quartz" in result.excerpt for result in results)

    other_project_results = await search_project_content(
        db_session,
        uuid4(),
        '"nebula quartz"',
    )
    assert other_project_results == []

    pdf_results = await search_project_content(
        db_session,
        project.id,
        '"nebula quartz"',
        file_format="pdf",
    )
    assert [result.format for result in pdf_results] == ["pdf"]

    for token in ("formula-search-token", "cached-search-token"):
        xlsx_results = await search_project_content(
            db_session,
            project.id,
            token,
            file_format="xlsx",
        )
        assert len(xlsx_results) == 1
        assert xlsx_results[0].format == "xlsx"


@pytest.mark.asyncio
async def test_project_search_order_is_stable_and_result_count_is_capped(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name=f"Search cap workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Search cap project {uuid4()}",
        status=ProjectStatus.ACTIVE,
    )
    db_session.add(project)
    await db_session.flush()
    asset = _asset(project.id, "pdf")
    db_session.add(asset)
    await db_session.flush()
    extraction = PdfExtraction(file_asset_id=asset.id, page_count=60)
    db_session.add(extraction)
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtractionPage(
                id=UUID(int=5000 - page_number),
                extraction_id=extraction.id,
                page_number=page_number,
                text="common search cap token appears on this page",
            )
            for page_number in range(1, 61)
        ]
    )
    await db_session.flush()

    results = await search_project_content(
        db_session,
        project.id,
        "search cap token",
        limit=100,
    )
    repeated_results = await search_project_content(
        db_session,
        project.id,
        "search cap token",
        limit=100,
    )

    assert len(results) == 50
    assert [result.location for result in results] == [
        result.location for result in repeated_results
    ]
    assert [result.location for result in results] == [
        f"Page {page_number}" for page_number in range(60, 10, -1)
    ]
    assert all(len(result.excerpt) <= 280 for result in results)


@pytest.mark.asyncio
async def test_project_search_pdf_query_can_use_gin_index(db_session: AsyncSession) -> None:
    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    explain_result = await db_session.execute(
        text(
            "EXPLAIN (COSTS OFF) "
            "SELECT id FROM pdf_extraction_pages "
            "WHERE to_tsvector('simple', text) "
            "@@ websearch_to_tsquery('simple', :query_text)"
        ),
        {"query_text": "searchable phrase"},
    )
    query_plan = "\n".join(row[0] for row in explain_result.all())

    assert "ix_pdf_extraction_pages_search_vector" in query_plan
