from typing import Any
from typing import cast as cast_type

import sqlalchemy.dialects.postgresql  # noqa: F401
from sqlalchemy import Index, Table, Text, cast, func, literal_column
from sqlalchemy.sql.elements import ColumnElement

from backend.app.models.csv_extraction import CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtractionBlock
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtractionPage
from backend.app.models.txt_extraction import TxtExtractionLine
from backend.app.models.xlsx_extraction import XlsxExtractionCell

SEARCH_CONFIG: ColumnElement[Any] = literal_column("'simple'")
_EMPTY_TEXT = literal_column("''", type_=Text())
_TEXT_SEPARATOR = literal_column("' '", type_=Text())
_FILENAME_SEPARATOR_PATTERN: ColumnElement[Any]
_FILENAME_REPLACEMENT: ColumnElement[Any]
_REGEXP_GLOBAL_FLAG: ColumnElement[Any]
_FILENAME_SEPARATOR_PATTERN = literal_column("'[^[:alnum:]]+'")
_FILENAME_REPLACEMENT = literal_column("' '")
_REGEXP_GLOBAL_FLAG = literal_column("'g'")


def _joined_text(*parts: ColumnElement[Any]) -> ColumnElement[Any]:
    normalized_parts = [func.coalesce(part, _EMPTY_TEXT) for part in parts]
    content: ColumnElement[Any] = normalized_parts[0]
    for part in normalized_parts[1:]:
        content = content + _TEXT_SEPARATOR + part
    return content


def pdf_search_content() -> ColumnElement[Any]:
    return PdfExtractionPage.text.expression


def docx_search_content() -> ColumnElement[Any]:
    return _joined_text(
        DocxExtractionBlock.text.expression,
        cast(DocxExtractionBlock.table_data, Text),
    )


def xlsx_search_content() -> ColumnElement[Any]:
    return _joined_text(
        cast(XlsxExtractionCell.value, Text),
        XlsxExtractionCell.formula.expression,
        cast(XlsxExtractionCell.cached_value, Text),
    )


def csv_search_content() -> ColumnElement[Any]:
    return cast(CsvExtractionRow.cells, Text)


def txt_search_content() -> ColumnElement[Any]:
    return TxtExtractionLine.text.expression


def file_asset_filename_search_vector() -> ColumnElement[Any]:
    normalized_filename = func.regexp_replace(
        FileAsset.original_filename.expression,
        _FILENAME_SEPARATOR_PATTERN,
        _FILENAME_REPLACEMENT,
        _REGEXP_GLOBAL_FLAG,
    )
    return func.to_tsvector(SEARCH_CONFIG, normalized_filename)


def pdf_search_vector() -> ColumnElement[Any]:
    return func.to_tsvector(SEARCH_CONFIG, pdf_search_content())


def docx_search_vector() -> ColumnElement[Any]:
    return func.to_tsvector(SEARCH_CONFIG, docx_search_content())


def xlsx_search_vector() -> ColumnElement[Any]:
    return func.to_tsvector(SEARCH_CONFIG, xlsx_search_content())


def csv_search_vector() -> ColumnElement[Any]:
    return func.to_tsvector(SEARCH_CONFIG, csv_search_content())


def txt_search_vector() -> ColumnElement[Any]:
    return func.to_tsvector(SEARCH_CONFIG, txt_search_content())


Index(
    "ix_pdf_extraction_pages_search_vector",
    pdf_search_vector(),
    postgresql_using="gin",
    _table=cast_type(Table, PdfExtractionPage.__table__),
)
Index(
    "ix_docx_extraction_blocks_search_vector",
    literal_column(
        "to_tsvector('simple'::regconfig, (COALESCE(text, ''::text) "
        "|| ' '::text) || COALESCE(table_data::text, ''::text))"
    ),
    postgresql_using="gin",
    _table=cast_type(Table, DocxExtractionBlock.__table__),
)
Index(
    "ix_xlsx_extraction_cells_search_vector",
    literal_column(
        "to_tsvector('simple'::regconfig, (((COALESCE(value::text, ''::text) "
        "|| ' '::text) || COALESCE(formula, ''::text)) || ' '::text) "
        "|| COALESCE(cached_value::text, ''::text))"
    ),
    postgresql_using="gin",
    _table=cast_type(Table, XlsxExtractionCell.__table__),
)
Index(
    "ix_csv_extraction_rows_search_vector",
    csv_search_vector(),
    postgresql_using="gin",
    _table=cast_type(Table, CsvExtractionRow.__table__),
)
Index(
    "ix_txt_extraction_lines_search_vector",
    txt_search_vector(),
    postgresql_using="gin",
    _table=cast_type(Table, TxtExtractionLine.__table__),
)
Index(
    "ix_file_assets_filename_search_vector",
    file_asset_filename_search_vector(),
    postgresql_using="gin",
    _table=cast_type(Table, FileAsset.__table__),
)
