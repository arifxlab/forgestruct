import signal
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.models.enums import WorkerState, WorkerType
from backend.app.workers import registration


@pytest.fixture(autouse=True)
def patch_worker_registry(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    state_update = AsyncMock()
    monkeypatch.setattr(registration, "register_worker", AsyncMock())
    monkeypatch.setattr(registration, "set_worker_state", state_update)
    monkeypatch.setattr(registration, "heartbeat_worker", AsyncMock())
    return state_update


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
