import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from backend.app.core import lifespan as lifespan_module
from backend.app.core.config import Settings
from fastapi import FastAPI


def build_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        processing_pdf_shutdown_drain_seconds=0.25,
    )


@pytest.mark.asyncio
async def test_application_lifespan_restarts_and_drains_parsers_before_closing_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    events: list[str] = []

    def start_csv_parser_executions() -> None:
        events.append("start-csv")

    def start_docx_parser_executions() -> None:
        events.append("start-docx")

    def start_xlsx_parser_executions() -> None:
        events.append("start-xlsx")

    def start_txt_parser_executions() -> None:
        events.append("start-txt")

    def start_transformation_process_executions() -> None:
        events.append("start-transformations")

    async def shutdown_parser_executions(parser_name: str, timeout_seconds: float) -> int:
        assert timeout_seconds == settings.processing_pdf_shutdown_drain_seconds
        events.append(f"drain-{parser_name}")
        return 0

    async def close_redis() -> None:
        events.append("redis")

    async def dispose_database() -> None:
        events.append("database")

    monkeypatch.setattr(lifespan_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(lifespan_module, "configure_logging", Mock())
    monkeypatch.setattr(
        lifespan_module,
        "start_csv_parser_executions",
        start_csv_parser_executions,
    )
    monkeypatch.setattr(
        lifespan_module,
        "start_docx_parser_executions",
        start_docx_parser_executions,
    )
    monkeypatch.setattr(
        lifespan_module,
        "start_xlsx_parser_executions",
        start_xlsx_parser_executions,
    )
    monkeypatch.setattr(
        lifespan_module,
        "start_txt_parser_executions",
        start_txt_parser_executions,
    )
    monkeypatch.setattr(
        lifespan_module,
        "start_transformation_process_executions",
        start_transformation_process_executions,
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_pdf_parser_executions",
        lambda timeout: shutdown_parser_executions("pdf", timeout),
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_csv_parser_executions",
        lambda timeout: shutdown_parser_executions("csv", timeout),
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_docx_parser_executions",
        lambda timeout: shutdown_parser_executions("docx", timeout),
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_xlsx_parser_executions",
        lambda timeout: shutdown_parser_executions("xlsx", timeout),
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_txt_parser_executions",
        lambda timeout: shutdown_parser_executions("txt", timeout),
    )
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_transformation_process_executions",
        lambda timeout: shutdown_parser_executions("transformations", timeout),
    )
    monkeypatch.setattr(lifespan_module, "close_redis_connection", close_redis)
    monkeypatch.setattr(lifespan_module, "dispose_database_engine", dispose_database)

    async with lifespan_module.lifespan(FastAPI()):
        events.append("running")

    assert events == [
        "start-csv",
        "start-docx",
        "start-xlsx",
        "start-txt",
        "start-transformations",
        "running",
        "drain-pdf",
        "drain-csv",
        "drain-docx",
        "drain-xlsx",
        "drain-txt",
        "drain-transformations",
        "redis",
        "database",
    ]


@pytest.mark.asyncio
async def test_the_rate_limit_lease_is_kept_only_while_the_application_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class Limiter:
        async def keep_lease(self) -> None:
            events.append("started")
            try:
                await asyncio.Event().wait()
            finally:
                events.append("stopped")

    async def shutdown(_settings: Settings) -> None:
        events.append("services closed")

    monkeypatch.setattr(lifespan_module, "get_settings", Mock(return_value=build_settings()))
    monkeypatch.setattr(lifespan_module, "configure_logging", Mock())
    monkeypatch.setattr(lifespan_module, "_shutdown_services", AsyncMock(side_effect=shutdown))
    application = FastAPI()
    application.state.api_rate_limiter = Limiter()

    async with lifespan_module.lifespan(application):
        await asyncio.sleep(0)
        assert events == ["started"]

    assert events == ["started", "stopped", "services closed"]
