from unittest.mock import Mock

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
async def test_application_lifespan_drains_pdf_parser_before_closing_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    events: list[str] = []

    async def shutdown_parser_executions(timeout_seconds: float) -> int:
        assert timeout_seconds == settings.processing_pdf_shutdown_drain_seconds
        events.append("drain")
        return 0

    async def close_redis() -> None:
        events.append("redis")

    async def dispose_database() -> None:
        events.append("database")

    monkeypatch.setattr(lifespan_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(lifespan_module, "configure_logging", Mock())
    monkeypatch.setattr(
        lifespan_module,
        "shutdown_pdf_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(lifespan_module, "close_redis_connection", close_redis)
    monkeypatch.setattr(lifespan_module, "dispose_database_engine", dispose_database)

    async with lifespan_module.lifespan(FastAPI()):
        events.append("running")

    assert events == ["running", "drain", "redis", "database"]
