import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.core.redis import close_redis_connection
from backend.app.db.session import dispose_database_engine
from backend.app.services.csv_extraction import (
    shutdown_csv_parser_executions,
    start_csv_parser_executions,
)
from backend.app.services.docx_extraction import (
    shutdown_docx_parser_executions,
    start_docx_parser_executions,
)
from backend.app.services.pdf_extraction import shutdown_pdf_parser_executions
from backend.app.services.transformation_process import (
    shutdown_transformation_process_executions,
    start_transformation_process_executions,
)
from backend.app.services.txt_extraction import (
    shutdown_txt_parser_executions,
    start_txt_parser_executions,
)
from backend.app.services.xlsx_extraction import (
    shutdown_xlsx_parser_executions,
    start_xlsx_parser_executions,
)

logger = get_logger(__name__)


async def _shutdown_services(settings: Settings) -> None:
    """Clean up every service in order, even when an earlier cleanup fails.

    Each cleanup is safe for a service that never started or only partly started.
    """

    try:
        await shutdown_pdf_parser_executions(settings.processing_pdf_shutdown_drain_seconds)
    finally:
        try:
            await shutdown_csv_parser_executions(settings.processing_pdf_shutdown_drain_seconds)
        finally:
            try:
                await shutdown_docx_parser_executions(
                    settings.processing_pdf_shutdown_drain_seconds
                )
            finally:
                try:
                    await shutdown_xlsx_parser_executions(
                        settings.processing_pdf_shutdown_drain_seconds
                    )
                finally:
                    try:
                        await shutdown_txt_parser_executions(
                            settings.processing_pdf_shutdown_drain_seconds
                        )
                    finally:
                        try:
                            await shutdown_transformation_process_executions(
                                settings.processing_pdf_shutdown_drain_seconds
                            )
                        finally:
                            try:
                                logger.info(
                                    "Closing Redis connections",
                                    extra={"event": "redis_connection_close"},
                                )
                                await close_redis_connection()
                            finally:
                                try:
                                    logger.info(
                                        "Disposing database engine",
                                        extra={"event": "database_engine_dispose"},
                                    )
                                    await dispose_database_engine()
                                finally:
                                    logger.info(
                                        "Application shutdown completed",
                                        extra={"event": "application_shutdown"},
                                    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, Any]]:
    """Manage application-wide infrastructure and logging lifecycle."""

    settings = get_settings()
    try:
        start_csv_parser_executions()
        start_docx_parser_executions()
        start_xlsx_parser_executions()
        start_txt_parser_executions()
        start_transformation_process_executions()
        configure_logging(settings.app_log_level)
        app.state.login_verification_semaphore = asyncio.Semaphore(
            settings.auth_login_max_concurrent_verifications
        )
        app.state.login_verification_semaphore_limit = (
            settings.auth_login_max_concurrent_verifications
        )

        logger.info(
            "Application startup initiated",
            extra={
                "event": "application_startup",
                "app_name": settings.app_name,
                "environment": settings.app_env,
            },
        )
    except BaseException:
        try:
            await _shutdown_services(settings)
        except Exception as cleanup_error:
            # The startup error is the cause, so report the cleanup error without raising it.
            logger.error(
                "Cleanup after failed application startup did not complete",
                extra={
                    "event": "application_startup_cleanup_failed",
                    "exception_type": type(cleanup_error).__name__,
                },
            )
        raise

    try:
        yield {}
    finally:
        await _shutdown_services(settings)
