from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import String, cast, desc, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import FromClause, Select

from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.search_indexes import (
    SEARCH_CONFIG,
    csv_search_content,
    csv_search_vector,
    docx_search_content,
    docx_search_vector,
    pdf_search_content,
    pdf_search_vector,
    xlsx_search_content,
    xlsx_search_vector,
)
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)

SearchFormat = Literal["pdf", "docx", "xlsx", "csv"]
MAX_SEARCH_RESULTS = 50
DEFAULT_SEARCH_RESULTS = 25
MAX_SEARCH_EXCERPT_LENGTH = 280


@dataclass(frozen=True, slots=True)
class ProjectSearchResult:
    file_id: UUID
    file_name: str
    format: SearchFormat
    location: str
    excerpt: str
    score: float


def _source_query(
    *,
    file_format: SearchFormat,
    source_id: ColumnElement[Any],
    content: ColumnElement[Any],
    vector: ColumnElement[Any],
    location: ColumnElement[Any],
    from_clause: FromClause,
    project_id: UUID,
    query: ColumnElement[Any],
) -> Select[Any]:
    return (
        select(
            literal(file_format, type_=String()).label("format"),
            FileAsset.id.label("file_id"),
            FileAsset.original_filename.label("file_name"),
            source_id.label("source_id"),
            location.label("location"),
            func.left(content, MAX_SEARCH_EXCERPT_LENGTH).label("excerpt"),
            func.ts_rank_cd(vector, query).label("score"),
        )
        .select_from(from_clause)
        .where(
            FileAsset.project_id == project_id,
            FileAsset.status != FileAssetStatus.DELETED,
            vector.op("@@")(query),
        )
    )


async def search_project_content(
    session: AsyncSession,
    project_id: UUID,
    query_text: str,
    file_format: SearchFormat | None = None,
    limit: int = DEFAULT_SEARCH_RESULTS,
) -> list[ProjectSearchResult]:
    """Search persisted extraction records within one project using PostgreSQL FTS."""

    bounded_limit = min(max(limit, 1), MAX_SEARCH_RESULTS)
    tsquery = func.websearch_to_tsquery(SEARCH_CONFIG, query_text)

    pdf_from = PdfExtractionPage.__table__.join(
        PdfExtraction.__table__, PdfExtractionPage.extraction_id == PdfExtraction.id
    ).join(FileAsset.__table__, PdfExtraction.file_asset_id == FileAsset.id)
    docx_from = DocxExtractionBlock.__table__.join(
        DocxExtraction.__table__, DocxExtractionBlock.extraction_id == DocxExtraction.id
    ).join(FileAsset.__table__, DocxExtraction.file_asset_id == FileAsset.id)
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
    )
    csv_from = CsvExtractionRow.__table__.join(
        CsvExtraction.__table__, CsvExtractionRow.extraction_id == CsvExtraction.id
    ).join(FileAsset.__table__, CsvExtraction.file_asset_id == FileAsset.id)

    source_queries: list[tuple[SearchFormat, Select[Any]]] = [
        (
            "pdf",
            _source_query(
                file_format="pdf",
                source_id=PdfExtractionPage.id.expression,
                content=pdf_search_content(),
                vector=pdf_search_vector(),
                location=literal("Page ") + cast(PdfExtractionPage.page_number, String()),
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
                from_clause=csv_from,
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
            combined_results.c.file_id,
            combined_results.c.file_name,
            combined_results.c.format,
            combined_results.c.location,
            combined_results.c.excerpt,
            combined_results.c.score,
        )
        .order_by(
            desc(combined_results.c.score),
            combined_results.c.file_id,
            combined_results.c.format,
            combined_results.c.source_id,
        )
        .limit(bounded_limit)
    )
    rows = (await session.execute(statement)).mappings().all()
    return [
        ProjectSearchResult(
            file_id=row["file_id"],
            file_name=row["file_name"],
            format=row["format"],
            location=row["location"],
            excerpt=row["excerpt"],
            score=float(row["score"]),
        )
        for row in rows
    ]
