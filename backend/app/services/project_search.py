from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import String, case, cast, desc, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import FromClause, Select

from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import FileAssetStatus, ProcessingOperationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.search_indexes import (
    SEARCH_CONFIG,
    csv_search_content,
    csv_search_vector,
    docx_search_content,
    docx_search_vector,
    file_asset_filename_search_vector,
    pdf_search_content,
    pdf_search_vector,
    txt_search_content,
    txt_search_vector,
    xlsx_search_content,
    xlsx_search_vector,
)
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)

SearchFormat = Literal["pdf", "docx", "xlsx", "csv", "txt"]
MAX_SEARCH_RESULTS = 50
DEFAULT_SEARCH_RESULTS = 25
MAX_SEARCH_OFFSET = 5000
MAX_SEARCH_QUERY_LENGTH = 256
MAX_SEARCH_EXCERPT_LENGTH = 280


@dataclass(frozen=True, slots=True)
class ProjectSearchResult:
    source_id: UUID
    file_id: UUID
    file_name: str
    format: SearchFormat
    location: str
    excerpt: str
    score: float
    extractor_version: str | None
    extracted_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProjectSearchPage:
    items: list[ProjectSearchResult]
    offset: int
    limit: int
    has_more: bool
    next_offset: int | None


def _source_query(
    *,
    file_format: SearchFormat,
    source_id: ColumnElement[Any],
    content: ColumnElement[Any],
    vector: ColumnElement[Any],
    location: ColumnElement[Any],
    extraction_operation_id: ColumnElement[Any],
    extractor_version: ColumnElement[Any],
    extracted_at: ColumnElement[Any],
    from_clause: FromClause,
    project_id: UUID,
    query: ColumnElement[Any],
) -> Select[Any]:
    content_match = vector.op("@@")(query)
    filename_vector = file_asset_filename_search_vector()
    filename_match = filename_vector.op("@@")(query)
    highlighted_content = case(
        (content_match, content),
        else_=FileAsset.original_filename,
    )
    return (
        select(
            literal(file_format, type_=String()).label("format"),
            FileAsset.id.label("file_id"),
            FileAsset.original_filename.label("file_name"),
            source_id.label("source_id"),
            location.label("location"),
            func.left(
                func.ts_headline(
                    SEARCH_CONFIG,
                    highlighted_content,
                    query,
                    literal("MaxWords=35, MinWords=15, StartSel=<b>, StopSel=</b>"),
                ),
                MAX_SEARCH_EXCERPT_LENGTH,
            ).label("excerpt"),
            func.greatest(
                func.ts_rank_cd(vector, query),
                func.ts_rank_cd(filename_vector, query),
            ).label("score"),
            extractor_version.label("extractor_version"),
            extracted_at.label("extracted_at"),
        )
        .select_from(from_clause)
        .where(
            FileAsset.project_id == project_id,
            FileAsset.status == FileAssetStatus.AVAILABLE,
            or_(
                extraction_operation_id.is_(None),
                ProcessingOperation.status == ProcessingOperationStatus.COMPLETED,
            ),
            or_(content_match, filename_match),
        )
    )


async def search_project_content(
    session: AsyncSession,
    project_id: UUID,
    query_text: str,
    file_format: SearchFormat | None = None,
    limit: int = DEFAULT_SEARCH_RESULTS,
    offset: int = 0,
) -> ProjectSearchPage:
    """Search persisted extraction records within one project using PostgreSQL FTS."""

    query_text = query_text.strip()
    if not query_text or "\x00" in query_text or len(query_text) > MAX_SEARCH_QUERY_LENGTH:
        raise ValueError("Search query must contain 1 to 256 non-null characters.")
    bounded_limit = min(max(limit, 1), MAX_SEARCH_RESULTS)
    bounded_offset = min(max(offset, 0), MAX_SEARCH_OFFSET)
    tsquery = func.websearch_to_tsquery(SEARCH_CONFIG, query_text)

    pdf_from = (
        PdfExtractionPage.__table__.join(
            PdfExtraction.__table__, PdfExtractionPage.extraction_id == PdfExtraction.id
        )
        .join(FileAsset.__table__, PdfExtraction.file_asset_id == FileAsset.id)
        .outerjoin(
            ProcessingOperation.__table__,
            PdfExtraction.processing_operation_id == ProcessingOperation.id,
        )
    )
    docx_from = (
        DocxExtractionBlock.__table__.join(
            DocxExtraction.__table__, DocxExtractionBlock.extraction_id == DocxExtraction.id
        )
        .join(FileAsset.__table__, DocxExtraction.file_asset_id == FileAsset.id)
        .outerjoin(
            ProcessingOperation.__table__,
            DocxExtraction.processing_operation_id == ProcessingOperation.id,
        )
    )
    xlsx_from = (
        XlsxExtractionCell.__table__.join(
            XlsxExtractionWorksheet.__table__,
            XlsxExtractionCell.worksheet_id == XlsxExtractionWorksheet.id,
        )
        .join(
            XlsxExtraction.__table__,
            XlsxExtractionWorksheet.extraction_id == XlsxExtraction.id,
        )
        .join(FileAsset.__table__, XlsxExtraction.file_asset_id == FileAsset.id)
        .outerjoin(
            ProcessingOperation.__table__,
            XlsxExtraction.processing_operation_id == ProcessingOperation.id,
        )
    )
    csv_from = (
        CsvExtractionRow.__table__.join(
            CsvExtraction.__table__, CsvExtractionRow.extraction_id == CsvExtraction.id
        )
        .join(FileAsset.__table__, CsvExtraction.file_asset_id == FileAsset.id)
        .outerjoin(
            ProcessingOperation.__table__,
            CsvExtraction.processing_operation_id == ProcessingOperation.id,
        )
    )
    txt_from = (
        TxtExtractionLine.__table__.join(
            TxtExtraction.__table__, TxtExtractionLine.extraction_id == TxtExtraction.id
        )
        .join(FileAsset.__table__, TxtExtraction.file_asset_id == FileAsset.id)
        .outerjoin(
            ProcessingOperation.__table__,
            TxtExtraction.processing_operation_id == ProcessingOperation.id,
        )
    )

    source_queries: list[tuple[SearchFormat, Select[Any]]] = [
        (
            "pdf",
            _source_query(
                file_format="pdf",
                source_id=PdfExtractionPage.id.expression,
                content=pdf_search_content(),
                vector=pdf_search_vector(),
                location=literal("Page ") + cast(PdfExtractionPage.page_number, String()),
                extraction_operation_id=PdfExtraction.processing_operation_id.expression,
                extractor_version=PdfExtraction.extractor_version.expression,
                extracted_at=PdfExtraction.created_at.expression,
                from_clause=pdf_from,
                project_id=project_id,
                query=tsquery,
            ),
        ),
        (
            "docx",
            _source_query(
                file_format="docx",
                source_id=DocxExtractionBlock.id.expression,
                content=docx_search_content(),
                vector=docx_search_vector(),
                location=(
                    literal("Block ")
                    + cast(DocxExtractionBlock.sequence_number, String())
                    + literal(" (")
                    + DocxExtractionBlock.block_type
                    + literal(")")
                ),
                extraction_operation_id=DocxExtraction.processing_operation_id.expression,
                extractor_version=DocxExtraction.extractor_version.expression,
                extracted_at=DocxExtraction.created_at.expression,
                from_clause=docx_from,
                project_id=project_id,
                query=tsquery,
            ),
        ),
        (
            "xlsx",
            _source_query(
                file_format="xlsx",
                source_id=XlsxExtractionCell.id.expression,
                content=xlsx_search_content(),
                vector=xlsx_search_vector(),
                location=(
                    literal("Worksheet ")
                    + XlsxExtractionWorksheet.name
                    + literal(", cell ")
                    + XlsxExtractionCell.coordinate
                ),
                extraction_operation_id=XlsxExtraction.processing_operation_id.expression,
                extractor_version=XlsxExtraction.extractor_version.expression,
                extracted_at=XlsxExtraction.created_at.expression,
                from_clause=xlsx_from,
                project_id=project_id,
                query=tsquery,
            ),
        ),
        (
            "csv",
            _source_query(
                file_format="csv",
                source_id=CsvExtractionRow.id.expression,
                content=csv_search_content(),
                vector=csv_search_vector(),
                location=literal("Row ") + cast(CsvExtractionRow.sequence_number, String()),
                extraction_operation_id=CsvExtraction.processing_operation_id.expression,
                extractor_version=CsvExtraction.extractor_version.expression,
                extracted_at=CsvExtraction.created_at.expression,
                from_clause=csv_from,
                project_id=project_id,
                query=tsquery,
            ),
        ),
        (
            "txt",
            _source_query(
                file_format="txt",
                source_id=TxtExtractionLine.id.expression,
                content=txt_search_content(),
                vector=txt_search_vector(),
                location=literal("Line ") + cast(TxtExtractionLine.sequence_number, String()),
                extraction_operation_id=TxtExtraction.processing_operation_id.expression,
                extractor_version=TxtExtraction.extractor_version.expression,
                extracted_at=TxtExtraction.created_at.expression,
                from_clause=txt_from,
                project_id=project_id,
                query=tsquery,
            ),
        ),
    ]
    matching_queries = [
        statement
        for source_format, statement in source_queries
        if file_format is None or source_format == file_format
    ]
    combined_results = union_all(*matching_queries).subquery("project_search_results")
    statement = (
        select(
            combined_results.c.source_id,
            combined_results.c.file_id,
            combined_results.c.file_name,
            combined_results.c.format,
            combined_results.c.location,
            combined_results.c.excerpt,
            combined_results.c.score,
            combined_results.c.extractor_version,
            combined_results.c.extracted_at,
        )
        .order_by(
            desc(combined_results.c.score),
            combined_results.c.file_id,
            combined_results.c.format,
            combined_results.c.source_id,
        )
        .limit(bounded_limit + 1)
        .offset(bounded_offset)
    )
    rows = (await session.execute(statement)).mappings().all()
    has_more = len(rows) > bounded_limit and bounded_offset + bounded_limit <= MAX_SEARCH_OFFSET
    items = [
        ProjectSearchResult(
            source_id=row["source_id"],
            file_id=row["file_id"],
            file_name=row["file_name"],
            format=row["format"],
            location=row["location"],
            excerpt=row["excerpt"],
            score=float(row["score"]),
            extractor_version=row["extractor_version"],
            extracted_at=row["extracted_at"],
        )
        for row in rows[:bounded_limit]
    ]
    next_offset = bounded_offset + len(items) if has_more else None
    return ProjectSearchPage(
        items=items,
        offset=bounded_offset,
        limit=bounded_limit,
        has_more=has_more,
        next_offset=next_offset,
    )
