"""Entry point for the durable processing worker."""

import asyncio
import logging
import signal
import tempfile
from contextlib import suppress
from uuid import uuid4

from backend.app.core.config import Settings, get_settings
from backend.app.core.disk_capacity import has_free_space
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import configure_logging
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkerState, WorkerType
from backend.app.services.csv_extraction import (
    shutdown_csv_parser_executions,
    start_csv_parser_executions,
)
from backend.app.services.docx_extraction import (
    shutdown_docx_parser_executions,
    start_docx_parser_executions,
)
from backend.app.services.pdf_extraction import shutdown_pdf_parser_executions
from backend.app.services.processing_operation_executor import ProcessingExecutionResult
from backend.app.services.processing_operation_worker import (
    ProcessingOperationExecutionError,
    ProcessingOperationWorker,
)
from backend.app.services.processing_worker_registry import (
    heartbeat_worker,
    register_worker,
    set_worker_state,
)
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
                    **describe_exception(error),
                },
            )
        except Exception as error:
            logger.error(
                "Processing worker iteration failed",
                extra={
                    "event": "processing_worker_iteration_failed",
                    "worker_id": worker_id,
                    "outcome": "iteration_failed",
                    "error_code": "processing_worker_iteration_failed",
                    **describe_exception(error),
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


async def _worker_heartbeat_loop(
    worker_id: str,
    shutdown_event: asyncio.Event,
    *,
    settings: Settings,
) -> None:
    volumes = (
        (settings.storage_local_path, settings.storage_min_free_bytes),
        (tempfile.gettempdir(), settings.temporary_min_free_bytes),
    )
    while True:
        state = WorkerState.STOPPING if shutdown_event.is_set() else None
        try:
            await heartbeat_worker(
                AsyncSessionFactory,
                worker_id,
                state=state,
                has_free_space=await asyncio.to_thread(has_free_space, volumes),
            )
        except Exception as error:
            logger.error(
                "Processing worker heartbeat failed",
                extra={
                    "event": "processing_worker_heartbeat_failed",
                    "worker_id": worker_id,
                    "outcome": "heartbeat_failed",
                    "error_code": "processing_worker_heartbeat_failed",
                    **describe_exception(error),
                },
            )
        await asyncio.sleep(settings.worker_heartbeat_interval_seconds)


async def run_worker() -> None:
    """Run the processing worker until SIGINT or SIGTERM requests shutdown."""

    settings = get_settings()
    start_csv_parser_executions()
    start_docx_parser_executions()
    start_xlsx_parser_executions()
    start_txt_parser_executions()
    start_transformation_process_executions()
    configure_logging(settings.app_log_level)
    worker_id = str(uuid4())
    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signal_handlers = {}
    primary_error: BaseException | None = None
    worker_registered = False
    heartbeat_task: asyncio.Task[None] | None = None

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

        await register_worker(AsyncSessionFactory, worker_id, WorkerType.PROCESSING)
        worker_registered = True
        await set_worker_state(
            AsyncSessionFactory,
            worker_id,
            WorkerState.READY,
        )
        heartbeat_task = asyncio.create_task(
            _worker_heartbeat_loop(
                worker_id,
                shutdown_event,
                settings=settings,
            ),
            name=f"processing-worker-heartbeat-{worker_id}",
        )
        logger.info(
            "Processing worker started",
            extra={
                "event": "processing_worker_started",
                "worker_id": worker_id,
                "state": WorkerState.READY.value,
            },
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
        shutdown_event.set()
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

        for parser_name, shutdown_parser in (
            ("CSV", shutdown_csv_parser_executions),
            ("DOCX", shutdown_docx_parser_executions),
            ("XLSX", shutdown_xlsx_parser_executions),
            ("TXT", shutdown_txt_parser_executions),
        ):
            try:
                remaining = await shutdown_parser(settings.processing_pdf_shutdown_drain_seconds)
                if remaining:
                    cleanup_errors.append(
                        (
                            f"draining {parser_name} parser executions",
                            TimeoutError(f"{remaining} parser execution(s) remain active"),
                        )
                    )
            except BaseException as drain_error:
                cleanup_errors.append((f"draining {parser_name} parser executions", drain_error))

        try:
            remaining = await shutdown_transformation_process_executions(
                settings.processing_pdf_shutdown_drain_seconds
            )
            if remaining:
                cleanup_errors.append(
                    (
                        "draining transformation process executions",
                        TimeoutError(f"{remaining} transformation process(es) remain active"),
                    )
                )
        except BaseException as drain_error:
            cleanup_errors.append(("draining transformation process executions", drain_error))

        if heartbeat_task is not None:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

        if worker_registered:
            for worker_state in (WorkerState.STOPPING, WorkerState.STOPPED):
                try:
                    await set_worker_state(
                        AsyncSessionFactory,
                        worker_id,
                        worker_state,
                    )
                except BaseException as state_error:
                    cleanup_errors.append(
                        (f"recording worker state {worker_state.value}", state_error)
                    )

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
