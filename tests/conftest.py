import pytest
from backend.app.services import pdf_extraction


@pytest.fixture(autouse=True)
def isolate_pdf_parser_execution_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", pdf_extraction._PdfParserExecutions())
