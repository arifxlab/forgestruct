import sys

import pytest
from backend.app.services import pdf_extraction
from backend.app.services.csv_extraction import start_csv_parser_executions
from backend.app.services.docx_extraction import start_docx_parser_executions
from backend.app.services.transformation_process import start_transformation_process_executions
from backend.app.services.txt_extraction import start_txt_parser_executions
from backend.app.services.xlsx_extraction import start_xlsx_parser_executions
from redis.asyncio import ConnectionPool


@pytest.fixture(autouse=True)
def isolate_rate_limit_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own connections, because each test has its own event loop.

    Every request uses this client, also in tests that never start or stop the application.
    """

    # Importing the module needs settings, which tests that never use it can lack.
    module = sys.modules.get("backend.app.core.redis")
    if module is None:
        return
    client = module.rate_limit_redis_client
    shared = client.connection_pool
    monkeypatch.setattr(
        client,
        "connection_pool",
        ConnectionPool(
            connection_class=shared.connection_class,
            max_connections=shared.max_connections,
            **shared.connection_kwargs,
        ),
    )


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
