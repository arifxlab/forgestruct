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
    worker = FileRegistrationWorker(
        session_factory=AsyncSessionFactory,
        staging=create_staging_backend(settings),
        storage=create_storage_backend(settings),
        settings=settings,
        worker_id=worker_id,
    )
    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signal_handlers = {}

    try:
        for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
            previous_signal_handlers[shutdown_signal] = signal.signal(
                shutdown_signal,
                lambda _signum, _frame: loop.call_soon_threadsafe(shutdown_event.set),
            )

        logger.info("Registration worker started", extra={"worker_id": worker_id})

        while not shutdown_event.is_set():
            try:
                result = await worker.run_once()
            except Exception:
                logger.exception(
                    "Registration worker iteration failed",
                    extra={"worker_id": worker_id},
                )
                result = None

            if result is not None and result.outcome is not RegistrationWorkerOutcome.NO_WORK:
                logger.info(
                    "Registration operation processed",
                    extra={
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

    finally:
        for shutdown_signal, previous_handler in previous_signal_handlers.items():
            signal.signal(shutdown_signal, previous_handler)
        logger.info("Registration worker stopped", extra={"worker_id": worker_id})
        await dispose_database_engine()


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()