import asyncio
import logging
import signal
from contextlib import suppress
from uuid import uuid4

from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.staging.factory import create_staging_backend
from backend.app.storage.factory import create_storage_backend

logger = logging.getLogger("forgestruct.registration_worker")
POLL_INTERVAL_SECONDS = 2


async def run_worker() -> None:
    """Run the durable file-registration worker until shutdown."""

    settings = get_settings()
    configure_logging(settings.app_log_level)
    worker_id = str(uuid4())
    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signal_handlers = {}
    primary_error: BaseException | None = None

    try:
        worker = FileRegistrationWorker(
            session_factory=AsyncSessionFactory,
            staging=create_staging_backend(settings),
            storage=create_storage_backend(settings),
            settings=settings,
            worker_id=worker_id,
        )
        for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
            previous_signal_handlers[shutdown_signal] = signal.signal(
                shutdown_signal,
                lambda _signum, _frame: loop.call_soon_threadsafe(shutdown_event.set),
            )

        logger.info(
            "Registration worker started",
            extra={"event": "registration_worker_started", "worker_id": worker_id},
        )

        while not shutdown_event.is_set():
            try:
                result = await worker.run_once()
            except Exception:
                logger.exception(
                    "Registration worker iteration failed",
                    extra={
                        "event": "registration_worker_iteration_failed",
                        "worker_id": worker_id,
                        "error_code": "registration_worker_iteration_failed",
                    },
                )
                result = None

            if result is not None and result.outcome is not RegistrationWorkerOutcome.NO_WORK:
                logger.info(
                    "Registration operation processed",
                    extra={
                        "event": "registration_operation_processed",
                        "worker_id": worker_id,
                        "operation_id": result.operation_id,
                        "outcome": result.outcome.value,
                    },
                )
            else:
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        shutdown_event.wait(),
                        timeout=POLL_INTERVAL_SECONDS,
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
            logger.info(
                "Registration worker stopped",
                extra={"event": "registration_worker_stopped", "worker_id": worker_id},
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
                    "Registration worker cleanup also failed while "
                    f"{operation} ({type(cleanup_error).__name__})."
                )
        elif len(cleanup_errors) == 1:
            raise cleanup_errors[0][1]
        elif cleanup_errors:
            raise BaseExceptionGroup(
                "Registration worker cleanup failed",
                [error for _operation, error in cleanup_errors],
            )


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
