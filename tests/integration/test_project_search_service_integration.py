from datetime import UTC, datetime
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
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.workspace import Workspace
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.project_search import search_project_content
from sqlalchemy import select, text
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
        for file_format in ("pdf", "docx", "xlsx", "csv", "txt")
    }
    assets["pdf"].original_filename = "filename-only-token.pdf"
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
    txt_operation = ProcessingOperation(
        file_asset_id=assets["txt"].id,
        operation_type=ProcessingOperationType.TXT_EXTRACTION,
        status=ProcessingOperationStatus.COMPLETED,
    )
    session.add_all(
        [pdf_extraction, docx_extraction, xlsx_extraction, csv_operation, txt_operation]
    )
    await session.flush()
    txt_extraction = TxtExtraction(
        file_asset_id=assets["txt"].id,
        processing_operation_id=txt_operation.id,
        source_sha256="e" * 64,
        encoding="utf-8",
        line_count=1,
        character_count=34,
    )
    session.add(txt_extraction)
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
            CsvExtractionRow(
                extraction_id=csv_extraction.id,
                sequence_number=9,
                cells=["nebula and quartz are separated"],
            ),
            TxtExtractionLine(
                extraction_id=txt_extraction.id,
                sequence_number=1,
                text="A nebula quartz phrase from a text file.",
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

    assert len(results.items) == 5

    assert {result.format for result in results.items} == {"pdf", "docx", "xlsx", "csv", "txt"}
    results_by_format = {result.format: result for result in results.items}
    assert results_by_format["pdf"].file_id == assets["pdf"].id
    assert results_by_format["pdf"].location == "Page 3"
    assert results_by_format["docx"].location == "Block 4 (table)"
    assert results_by_format["xlsx"].location == "Worksheet Search Data, cell A1"
    assert results_by_format["csv"].location == "Row 8"
    assert results_by_format["txt"].location == "Line 1"
    assert all(
        "nebula quartz" in result.excerpt.replace("<b>", "").replace("</b>", "")
        for result in results.items
    )
    assert all(result.score > 0 for result in results.items)
    assert all(result.extracted_at is not None for result in results.items)

    other_project_results = await search_project_content(
        db_session,
        uuid4(),
        '"nebula quartz"',
    )
    assert other_project_results.items == []

    pdf_results = await search_project_content(
        db_session,
        project.id,
        '"nebula quartz"',
        file_format="pdf",
    )
    assert [result.format for result in pdf_results.items] == ["pdf"]

    filename_results = await search_project_content(
        db_session,
        project.id,
        "filename",
        file_format="pdf",
    )
    assert len(filename_results.items) == 1
    assert filename_results.items[0].file_name == "filename-only-token.pdf"
    assert "filename-only-token.pdf" in filename_results.items[0].excerpt.replace(
        "<b>", ""
    ).replace("</b>", "")

    for token in ("formula-search-token", "cached-search-token"):
        xlsx_results = await search_project_content(
            db_session,
            project.id,
            token,
            file_format="xlsx",
        )
        assert len(xlsx_results.items) == 1
        assert xlsx_results.items[0].format == "xlsx"


@pytest.mark.asyncio
async def test_project_search_tracks_content_replacement_without_duplicate_results(
    db_session: AsyncSession,
) -> None:
    project, assets = await _seed_project_search_data(db_session)
    extraction = await db_session.scalar(
        select(PdfExtraction).where(PdfExtraction.file_asset_id == assets["pdf"].id)
    )
    assert extraction is not None
    page = PdfExtractionPage(
        extraction_id=extraction.id,
        page_number=100,
        text="stable-content-lifecycle-token",
    )
    db_session.add(page)
    await db_session.flush()

    first_attempt = await search_project_content(
        db_session,
        project.id,
        "stable-content-lifecycle-token",
    )
    duplicate_attempt = await search_project_content(
        db_session,
        project.id,
        "stable-content-lifecycle-token",
    )
    assert len(first_attempt.items) == 1
    assert len(duplicate_attempt.items) == 1
    assert first_attempt.items[0].source_id == duplicate_attempt.items[0].source_id

    page.text = "revised-content-lifecycle-token"
    await db_session.flush()
    old_results = await search_project_content(
        db_session,
        project.id,
        "stable-content-lifecycle-token",
    )
    revised_results = await search_project_content(
        db_session,
        project.id,
        "revised-content-lifecycle-token",
    )
    assert old_results.items == []
    assert len(revised_results.items) == 1
    assert revised_results.items[0].source_id == page.id


@pytest.mark.asyncio
async def test_project_search_excludes_failed_extractions_and_deleted_files(
    db_session: AsyncSession,
) -> None:
    project, _assets = await _seed_project_search_data(db_session)
    failed_asset = _asset(project.id, "pdf")
    deleted_asset = _asset(project.id, "pdf")
    failed_operation = ProcessingOperation(
        file_asset_id=failed_asset.id,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=ProcessingOperationStatus.FAILED,
    )
    db_session.add_all([failed_asset, deleted_asset, failed_operation])
    await db_session.flush()
    deletion_operation = ProcessingOperation(
        file_asset_id=deleted_asset.id,
        operation_type=ProcessingOperationType.FILE_PURGE,
        status=ProcessingOperationStatus.PENDING,
        operation_key=f"search-purge-{uuid4()}",
    )
    db_session.add(deletion_operation)
    await db_session.flush()
    deleted_asset.deletion_operation_id = deletion_operation.id
    deleted_asset.deleted_at = datetime.now(UTC)
    deleted_asset.original_filename = None
    deleted_asset.original_extension = None
    deleted_asset.declared_media_type = None
    deleted_asset.sha256 = None
    deleted_asset.storage_backend = None
    deleted_asset.storage_key = None
    deleted_asset.size_bytes = 0
    deleted_asset.status = FileAssetStatus.DELETED
    await db_session.flush()
    failed_extraction = PdfExtraction(
        file_asset_id=failed_asset.id,
        processing_operation_id=failed_operation.id,
        page_count=1,
    )
    deleted_extraction = PdfExtraction(file_asset_id=deleted_asset.id, page_count=1)
    db_session.add_all([failed_extraction, deleted_extraction])
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtractionPage(
                extraction_id=failed_extraction.id,
                page_number=1,
                text="failed-operation-only-token",
            ),
            PdfExtractionPage(
                extraction_id=deleted_extraction.id,
                page_number=1,
                text="tombstoned-content-only-token",
            ),
        ]
    )
    await db_session.flush()

    failed_results = await search_project_content(
        db_session,
        project.id,
        "failed-operation-only-token",
    )
    deleted_results = await search_project_content(
        db_session,
        project.id,
        "tombstoned-content-only-token",
    )

    assert failed_results.items == []
    assert deleted_results.items == []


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

    first_page = await search_project_content(
        db_session,
        project.id,
        "search cap token",
        limit=100,
    )
    repeated_first_page = await search_project_content(
        db_session,
        project.id,
        "search cap token",
        limit=100,
    )
    second_page = await search_project_content(
        db_session,
        project.id,
        "search cap token",
        limit=50,
        offset=50,
    )

    assert len(first_page.items) == 50
    assert first_page.has_more is True
    assert first_page.next_offset == 50
    assert [result.location for result in first_page.items] == [
        result.location for result in repeated_first_page.items
    ]
    assert [result.location for result in first_page.items] == [
        f"Page {page_number}" for page_number in range(60, 10, -1)
    ]
    assert all(len(result.excerpt) <= 280 for result in first_page.items)
    assert len(second_page.items) == 10
    assert second_page.has_more is False
    assert second_page.next_offset is None
    assert not {result.location for result in first_page.items}.intersection(
        result.location for result in second_page.items
    )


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


@pytest.mark.asyncio
async def test_project_search_txt_and_filename_queries_can_use_gin_indexes(
    db_session: AsyncSession,
) -> None:
    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    for table_name, expression, index_name in (
        (
            "txt_extraction_lines",
            "to_tsvector('simple', text)",
            "ix_txt_extraction_lines_search_vector",
        ),
        (
            "file_assets",
            "to_tsvector('simple', regexp_replace(original_filename, '[^[:alnum:]]+', ' ', 'g'))",
            "ix_file_assets_filename_search_vector",
        ),
    ):
        explain_result = await db_session.execute(
            text(
                f"EXPLAIN (COSTS OFF) SELECT id FROM {table_name} "
                f"WHERE {expression} @@ websearch_to_tsquery('simple', :query_text)"
            ),
            {"query_text": "searchable phrase"},
        )
        query_plan = "\n".join(row[0] for row in explain_result.all())
        assert index_name in query_plan
