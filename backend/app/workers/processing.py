"""Entry point for the durable processing worker."""

import asyncio
import logging
import signal
from contextlib import suppress
from uuid import uuid4

from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.services.pdf_extraction import shutdown_pdf_parser_executions
from backend.app.services.processing_operation_executor import ProcessingExecutionResult
from backend.app.services.processing_operation_worker import (
    ProcessingOperationExecutionError,
    ProcessingOperationWorker,
)

logger = logging.getLogger("forgestruct.processing_worker")


async def _run_worker_loop(
    worker: ProcessingOperationWorker,
    shutdown_event: asyncio.Event,
    *,
    worker_id: str,
    poll_interval_seconds: float,
) -> None:
    while not shutdown_event.is_set():
        result: ProcessingExecutionResult | None = None
        try:
            result = await worker.run_once()
        except ProcessingOperationExecutionError as error:
            logger.error(
                "Processing operation execution failed",
                extra={
                    "event": "processing_operation_execution_failed",
                    "worker_id": worker_id,
                    "operation_id": error.operation_id,
                    "outcome": "iteration_failed",
                    "error_code": "processing_operation_execution_failed",
                },
            )
        except Exception:
            logger.error(
                "Processing worker iteration failed",
                extra={
                    "event": "processing_worker_iteration_failed",
                    "worker_id": worker_id,
                    "outcome": "iteration_failed",
                    "error_code": "processing_worker_iteration_failed",
                },
            )
        else:
            if result is not None:
                logger.info(
                    "Processing operation processed",
                    extra={
                        "event": "processing_operation_processed",
                        "worker_id": worker_id,
                        "operation_id": result.operation_id,
                        "outcome": result.outcome.value,
                    },
                )

        if shutdown_event.is_set():
            return

        if result is None:
            with suppress(TimeoutError):
                await asyncio.wait_for(
                    shutdown_event.wait(),
                    timeout=poll_interval_seconds,
                )


async def run_worker() -> None:
    """Run the processing worker until SIGINT or SIGTERM requests shutdown."""

    settings = get_settings()
    configure_logging(settings.app_log_level)
    worker_id = str(uuid4())
    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signal_handlers = {}
    primary_error: BaseException | None = None

    try:
        worker = ProcessingOperationWorker(
            session_factory=AsyncSessionFactory,
            settings=settings,
            worker_id=worker_id,
        )

        for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
            previous_signal_handlers[shutdown_signal] = signal.signal(
                shutdown_signal,
                lambda _signum, _frame: loop.call_soon_threadsafe(shutdown_event.set),
            )

        logger.info(
            "Processing worker started",
            extra={"event": "processing_worker_started", "worker_id": worker_id},
        )
        await _run_worker_loop(
            worker,
            shutdown_event,
            worker_id=worker_id,
            poll_interval_seconds=settings.processing_worker_poll_interval_seconds,
        )
    except BaseException as error:
        primary_error = error
        raise
    finally:
        cleanup_errors: list[tuple[str, BaseException]] = []
        for shutdown_signal, previous_handler in previous_signal_handlers.items():
            try:
                signal.signal(shutdown_signal, previous_handler)
            except BaseException as restoration_error:
                cleanup_errors.append((f"restoring {shutdown_signal.name}", restoration_error))

        try:
            await shutdown_pdf_parser_executions(settings.processing_pdf_shutdown_drain_seconds)
        except BaseException as drain_error:
            cleanup_errors.append(("draining PDF parser executions", drain_error))

        try:
            logger.info(
                "Processing worker stopped",
                extra={"event": "processing_worker_stopped", "worker_id": worker_id},
            )
        except BaseException as logging_error:
            cleanup_errors.append(("logging worker shutdown", logging_error))

        try:
            await dispose_database_engine()
        except BaseException as disposal_error:
            cleanup_errors.append(("disposing the database engine", disposal_error))

        if primary_error is not None:
            for operation, cleanup_error in cleanup_errors:
                primary_error.add_note(
                    "Processing worker cleanup also failed while "
                    f"{operation} ({type(cleanup_error).__name__})."
                )
        elif len(cleanup_errors) == 1:
            raise cleanup_errors[0][1]
        elif cleanup_errors:
            raise BaseExceptionGroup(
                "Processing worker cleanup failed",
                [error for _operation, error in cleanup_errors],
            )


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
