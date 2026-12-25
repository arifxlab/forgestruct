import pytest
from backend.app.services import pdf_extraction
from backend.app.services.csv_extraction import start_csv_parser_executions
from backend.app.services.docx_extraction import start_docx_parser_executions
from backend.app.services.transformation_process import start_transformation_process_executions
from backend.app.services.txt_extraction import start_txt_parser_executions
from backend.app.services.xlsx_extraction import start_xlsx_parser_executions


@pytest.fixture(autouse=True)
def isolate_pdf_parser_execution_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", pdf_extraction._PdfParserExecutions())


@pytest.fixture(autouse=True)
def reopen_parser_and_transformation_admission() -> None:
    start_csv_parser_executions()
    start_docx_parser_executions()
    start_xlsx_parser_executions()
    start_txt_parser_executions()
    start_transformation_process_executions()
