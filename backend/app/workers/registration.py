import asyncio
import logging
import signal
import time
from contextlib import suppress
from uuid import uuid4

from backend.app.core.config import get_settings
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import configure_logging
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkerState, WorkerType
from backend.app.scanning.factory import create_malware_scanner
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.processing_worker_registry import (
    heartbeat_worker,
    register_worker,
    set_worker_state,
)
from backend.app.services.registration_staging_recovery import (
    RECOVERY_BATCH_SIZE,
    RegistrationStagingRecovery,
)
from backend.app.services.registration_storage_cleanup import (
    CLEANUP_BATCH_SIZE,
    RegistrationStorageCleanup,
)
from backend.app.staging.factory import create_staging_backend
from backend.app.storage.factory import create_storage_backend

logger = logging.getLogger("forgestruct.registration_worker")
POLL_INTERVAL_SECONDS = 2


async def _worker_heartbeat_loop(
    worker_id: str,
    shutdown_event: asyncio.Event,
    *,
    heartbeat_interval_seconds: float,
) -> None:
    while True:
        state = WorkerState.STOPPING if shutdown_event.is_set() else None
        try:
            await heartbeat_worker(AsyncSessionFactory, worker_id, state=state)
        except Exception as error:
            logger.error(
                "Registration worker heartbeat failed",
                extra={
                    "event": "registration_worker_heartbeat_failed",
                    "worker_id": worker_id,
                    "outcome": "heartbeat_failed",
                    "error_code": "registration_worker_heartbeat_failed",
                    **describe_exception(error),
                },
            )
        await asyncio.sleep(heartbeat_interval_seconds)


async def _recover_staging_cleanups(
    recovery: RegistrationStagingRecovery, cleanup: RegistrationStorageCleanup, worker_id: str
) -> bool:
    """Run one batch of each cleanup; return whether more due cleanups may be waiting."""

    more_due = False
    try:
        more_due = (await recovery.run_once()).claimed_count >= RECOVERY_BATCH_SIZE
    except Exception:
        logger.exception(
            "Registration staging recovery iteration failed",
            extra={
                "event": "registration_staging_recovery_iteration_failed",
                "worker_id": worker_id,
                "error_code": "registration_staging_recovery_iteration_failed",
            },
        )
    # Separate, so that a failure in one cleanup neither skips the other nor hides its result.
    try:
        more_due |= (await cleanup.run_once()).claimed_count >= CLEANUP_BATCH_SIZE
    except Exception:
        logger.exception(
            "Registration storage cleanup iteration failed",
            extra={
                "event": "registration_storage_cleanup_iteration_failed",
                "worker_id": worker_id,
                "error_code": "registration_storage_cleanup_iteration_failed",
            },
        )
    return more_due


async def run_worker() -> None:
    """Run the durable file-registration worker until shutdown."""

    settings = get_settings()
    configure_logging(settings.app_log_level)
    worker_id = str(uuid4())
    shutdown_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_signal_handlers = {}
    primary_error: BaseException | None = None
    worker_registered = False
    heartbeat_task: asyncio.Task[None] | None = None

    try:
        staging = create_staging_backend(settings)
        storage = create_storage_backend(settings)
        worker = FileRegistrationWorker(
            session_factory=AsyncSessionFactory,
            staging=staging,
            storage=storage,
            settings=settings,
            worker_id=worker_id,
            scanner=create_malware_scanner(settings),
        )
        recovery = RegistrationStagingRecovery(
            AsyncSessionFactory,
            staging,
            retry_seconds=settings.registration_staging_cleanup_retry_seconds,
        )
        cleanup = RegistrationStorageCleanup.from_settings(
            AsyncSessionFactory, staging, storage, settings
        )
        next_recovery_at = time.monotonic()
        for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
            previous_signal_handlers[shutdown_signal] = signal.signal(
                shutdown_signal,
                lambda _signum, _frame: loop.call_soon_threadsafe(shutdown_event.set),
            )

        await register_worker(AsyncSessionFactory, worker_id, WorkerType.REGISTRATION)
        worker_registered = True
        await set_worker_state(AsyncSessionFactory, worker_id, WorkerState.READY)
        heartbeat_task = asyncio.create_task(
            _worker_heartbeat_loop(
                worker_id,
                shutdown_event,
                heartbeat_interval_seconds=settings.worker_heartbeat_interval_seconds,
            ),
            name=f"registration-worker-heartbeat-{worker_id}",
        )
        logger.info(
            "Registration worker started",
            extra={
                "event": "registration_worker_started",
                "worker_id": worker_id,
                "state": WorkerState.READY.value,
            },
        )

        while not shutdown_event.is_set():
            # Checked between operations, so a busy queue cannot postpone recovery indefinitely.
            if time.monotonic() >= next_recovery_at and not await _recover_staging_cleanups(
                recovery, cleanup, worker_id
            ):
                next_recovery_at = (
                    time.monotonic() + settings.registration_staging_cleanup_retry_seconds
                )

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
        shutdown_event.set()
        cleanup_errors: list[tuple[str, BaseException]] = []
        for shutdown_signal, previous_handler in previous_signal_handlers.items():
            try:
                signal.signal(shutdown_signal, previous_handler)
            except BaseException as restoration_error:
                cleanup_errors.append((f"restoring {shutdown_signal.name}", restoration_error))

        if heartbeat_task is not None:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

        if worker_registered:
            for worker_state in (WorkerState.STOPPING, WorkerState.STOPPED):
                try:
                    await set_worker_state(AsyncSessionFactory, worker_id, worker_state)
                except BaseException as state_error:
                    cleanup_errors.append(
                        (f"recording worker state {worker_state.value}", state_error)
                    )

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
