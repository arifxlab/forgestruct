import signal
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.models.enums import WorkerState, WorkerType
from backend.app.services.file_registration_worker import (
    RegistrationWorkerOutcome,
    RegistrationWorkerResult,
)
from backend.app.services.registration_staging_recovery import (
    RECOVERY_BATCH_SIZE,
    StagingRecoveryResult,
)
from backend.app.services.registration_storage_cleanup import (
    CLEANUP_BATCH_SIZE,
    RegistrationStorageCleanup,
    RegistrationStorageCleanupResult,
)
from backend.app.workers import registration


@pytest.fixture(autouse=True)
def patch_worker_registry(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    state_update = AsyncMock()
    monkeypatch.setattr(registration, "register_worker", AsyncMock())
    monkeypatch.setattr(registration, "set_worker_state", state_update)
    monkeypatch.setattr(registration, "heartbeat_worker", AsyncMock())
    return state_update


@pytest.fixture(autouse=True)
def recovery_run_once(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    run_once = AsyncMock(return_value=StagingRecoveryResult())
    monkeypatch.setattr(
        registration,
        "RegistrationStagingRecovery",
        lambda *_args, **_kwargs: Mock(run_once=run_once),
    )
    return run_once


@pytest.fixture(autouse=True)
def cleanup_run_once(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    run_once = AsyncMock(return_value=RegistrationStorageCleanupResult(0, 0, 0, 0))
    monkeypatch.setattr(RegistrationStorageCleanup, "run_once", run_once)
    return run_once


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", ["recovery", "cleanup"])
async def test_failure_in_one_cleanup_neither_skips_nor_hides_the_other(failing: str) -> None:
    error = RuntimeError("database down")
    recovery = Mock(
        run_once=AsyncMock(
            return_value=StagingRecoveryResult(
                recovered=tuple(uuid4() for _ in range(RECOVERY_BATCH_SIZE))
            )
        )
    )
    cleanup = Mock(
        run_once=AsyncMock(
            return_value=RegistrationStorageCleanupResult(0, CLEANUP_BATCH_SIZE, 0, 0)
        )
    )
    {"recovery": recovery, "cleanup": cleanup}[failing].run_once.side_effect = error

    assert await registration._recover_staging_cleanups(recovery, cleanup, "worker") is True
    recovery.run_once.assert_awaited_once()
    cleanup.run_once.assert_awaited_once()


@pytest.mark.asyncio
async def test_cleanup_failure_does_not_replace_primary_worker_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailingWorker:
        async def run_once(self) -> None:
            raise KeyboardInterrupt("primary worker failure")

    monkeypatch.setattr(registration, "get_settings", get_settings)
    monkeypatch.setattr(registration, "FileRegistrationWorker", lambda **_kwargs: FailingWorker())
    monkeypatch.setattr(registration, "create_staging_backend", lambda _settings: object())
    monkeypatch.setattr(registration, "create_storage_backend", lambda _settings: object())
    session_factory = object()
    worker_uuid = uuid4()
    monkeypatch.setattr(registration, "AsyncSessionFactory", session_factory)
    monkeypatch.setattr(registration, "uuid4", Mock(return_value=worker_uuid))
    monkeypatch.setattr(registration, "configure_logging", Mock())
    monkeypatch.setattr(registration.signal, "signal", Mock(return_value=signal.SIG_DFL))
    dispose = AsyncMock(side_effect=RuntimeError("cleanup exception detail"))
    monkeypatch.setattr(registration, "dispose_database_engine", dispose)

    with pytest.raises(KeyboardInterrupt, match="primary worker failure") as error:
        await registration.run_worker()

    dispose.assert_awaited_once()
    assert any("RuntimeError" in note for note in error.value.__notes__)
    registration.register_worker.assert_awaited_once_with(
        session_factory,
        str(worker_uuid),
        WorkerType.REGISTRATION,
    )


@pytest.mark.asyncio
async def test_registration_worker_stops_gracefully_after_signal(
    monkeypatch: pytest.MonkeyPatch,
    patch_worker_registry: AsyncMock,
) -> None:
    class IdleWorker:
        async def run_once(self) -> None:
            return None

    def install_and_signal(_signum: int, handler: object) -> object:
        if callable(handler):
            handler(signal.SIGTERM, None)
        return signal.SIG_DFL

    monkeypatch.setattr(registration, "get_settings", get_settings)
    monkeypatch.setattr(registration, "FileRegistrationWorker", lambda **_kwargs: IdleWorker())
    monkeypatch.setattr(registration, "create_staging_backend", lambda _settings: object())
    monkeypatch.setattr(registration, "create_storage_backend", lambda _settings: object())
    session_factory = object()
    worker_uuid = uuid4()
    monkeypatch.setattr(registration, "AsyncSessionFactory", session_factory)
    monkeypatch.setattr(registration, "uuid4", Mock(return_value=worker_uuid))
    monkeypatch.setattr(registration, "configure_logging", Mock())
    monkeypatch.setattr(registration.signal, "signal", install_and_signal)
    dispose = AsyncMock()
    monkeypatch.setattr(registration, "dispose_database_engine", dispose)

    await registration.run_worker()

    dispose.assert_awaited_once()
    registration.register_worker.assert_awaited_once_with(
        session_factory,
        str(worker_uuid),
        WorkerType.REGISTRATION,
    )
    assert [call.args[2] for call in patch_worker_registry.await_args_list] == [
        WorkerState.READY,
        WorkerState.STOPPING,
        WorkerState.STOPPED,
    ]


@pytest.mark.asyncio
async def test_busy_worker_recovers_staging_on_schedule_and_survives_its_failures(
    monkeypatch: pytest.MonkeyPatch, recovery_run_once: AsyncMock
) -> None:
    """Drive the loop with a fake clock that advances 100 seconds per processed operation."""

    clock = 0.0
    recovery_times: list[float] = []
    full_batch = StagingRecoveryResult(recovered=tuple(uuid4() for _ in range(RECOVERY_BATCH_SIZE)))
    outcomes = iter([full_batch, RuntimeError("database down"), StagingRecoveryResult()])

    async def recover() -> StagingRecoveryResult:
        recovery_times.append(clock)
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    class BusyWorker:
        async def run_once(self) -> RegistrationWorkerResult:
            nonlocal clock
            clock += 100
            if clock >= 600:
                raise KeyboardInterrupt
            return RegistrationWorkerResult(uuid4(), RegistrationWorkerOutcome.COMPLETED)

    recovery_run_once.side_effect = recover
    monkeypatch.setattr(registration, "time", Mock(monotonic=lambda: clock))
    monkeypatch.setattr(registration, "FileRegistrationWorker", lambda **_kwargs: BusyWorker())
    monkeypatch.setattr(registration, "create_staging_backend", lambda _settings: object())
    monkeypatch.setattr(registration, "create_storage_backend", lambda _settings: object())
    monkeypatch.setattr(registration, "configure_logging", Mock())
    monkeypatch.setattr(registration.signal, "signal", Mock(return_value=signal.SIG_DFL))
    monkeypatch.setattr(registration, "dispose_database_engine", AsyncMock())

    with pytest.raises(KeyboardInterrupt):
        await registration.run_worker()

    # A full batch continues at once; a failed one waits for the 300-second retry delay.
    assert recovery_times == [0, 100, 400]
