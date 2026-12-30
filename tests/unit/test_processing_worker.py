import asyncio
import logging
import signal
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core import disk_capacity
from backend.app.core.config import Settings
from backend.app.core.disk_capacity import VolumeSpace
from backend.app.models.enums import WorkerState
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingExecutionResult,
)
from backend.app.workers import processing as processing_module


@pytest.fixture(autouse=True)
def processing_worker_registry(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    state_update = AsyncMock()
    monkeypatch.setattr(processing_module, "register_worker", AsyncMock())
    monkeypatch.setattr(processing_module, "set_worker_state", state_update)
    monkeypatch.setattr(processing_module, "heartbeat_worker", AsyncMock())
    return state_update


@pytest.fixture(autouse=True)
def parser_shutdown_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def drain_parser(_timeout_seconds: float) -> int:
        return 0

    monkeypatch.setattr(processing_module, "shutdown_pdf_parser_executions", drain_parser)
    monkeypatch.setattr(processing_module, "shutdown_csv_parser_executions", drain_parser)
    monkeypatch.setattr(processing_module, "shutdown_docx_parser_executions", drain_parser)
    monkeypatch.setattr(processing_module, "shutdown_xlsx_parser_executions", drain_parser)
    monkeypatch.setattr(processing_module, "shutdown_txt_parser_executions", drain_parser)
    monkeypatch.setattr(processing_module, "start_csv_parser_executions", Mock())
    monkeypatch.setattr(processing_module, "start_txt_parser_executions", Mock())
    monkeypatch.setattr(
        processing_module,
        "shutdown_transformation_process_executions",
        drain_parser,
    )
    monkeypatch.setattr(processing_module, "start_transformation_process_executions", Mock())


def build_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        processing_worker_poll_interval_seconds=1,
    )


@pytest.mark.asyncio
async def test_worker_stops_after_signal_without_claiming_again_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    processing_worker_registry: AsyncMock,
) -> None:
    settings = build_settings()
    handlers: dict[signal.Signals, object] = {}
    signal_changes: list[tuple[signal.Signals, object]] = []
    worker_calls: list[bool] = []

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        previous = handlers.get(signum, signal.SIG_DFL)
        handlers[signum] = handler
        signal_changes.append((signum, handler))
        return previous

    result = ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED)
    cleanup_order: list[str] = []

    class FakeWorker:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def run_once(self) -> ProcessingExecutionResult:
            worker_calls.append(True)
            handler = handlers[signal.SIGTERM]
            assert callable(handler)
            handler(signal.SIGTERM, None)
            await asyncio.sleep(0)
            return result

    async def shutdown_parser_executions(timeout_seconds: float) -> int:
        cleanup_order.append("drain")
        assert timeout_seconds == settings.processing_pdf_shutdown_drain_seconds
        return 0

    def start_csv_parser_executions() -> None:
        cleanup_order.append("start-csv")

    def start_txt_parser_executions() -> None:
        cleanup_order.append("start-txt")

    async def dispose_database() -> None:
        cleanup_order.append("dispose")

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", set_signal_handler)
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", FakeWorker)
    monkeypatch.setattr(
        processing_module,
        "start_csv_parser_executions",
        start_csv_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "start_txt_parser_executions",
        start_txt_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_pdf_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_csv_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_docx_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_xlsx_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_txt_parser_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(
        processing_module,
        "shutdown_transformation_process_executions",
        shutdown_parser_executions,
    )
    monkeypatch.setattr(processing_module, "dispose_database_engine", dispose_database)

    with caplog.at_level(logging.INFO, logger="forgestruct.processing_worker"):
        await processing_module.run_worker()

    assert len(worker_calls) == 1
    assert len(signal_changes) == 4
    assert cleanup_order == [
        "start-csv",
        "start-txt",
        "drain",
        "drain",
        "drain",
        "drain",
        "drain",
        "drain",
        "dispose",
    ]
    assert [call.args[2] for call in processing_worker_registry.await_args_list] == [
        WorkerState.READY,
        WorkerState.STOPPING,
        WorkerState.STOPPED,
    ]
    processed_record = next(
        record for record in caplog.records if record.message == "Processing operation processed"
    )
    assert processed_record.__dict__["worker_id"]
    assert processed_record.__dict__["operation_id"] == result.operation_id
    assert processed_record.__dict__["outcome"] == "completed"


@pytest.mark.asyncio
async def test_iteration_error_is_logged_safely_and_worker_keeps_polling(
    caplog: pytest.LogCaptureFixture,
) -> None:
    shutdown_event = asyncio.Event()

    class FailingOnceWorker:
        calls = 0

        async def run_once(self) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("secret or document content")
            shutdown_event.set()
            return None

    worker = FailingOnceWorker()

    with caplog.at_level(logging.ERROR, logger="forgestruct.processing_worker"):
        await processing_module._run_worker_loop(
            worker,  # type: ignore[arg-type]
            shutdown_event,
            worker_id="worker-test",
            poll_interval_seconds=0.01,
        )

    assert worker.calls == 2
    error_record = next(
        record
        for record in caplog.records
        if record.message == "Processing worker iteration failed"
    )
    assert error_record.__dict__["worker_id"] == "worker-test"
    assert error_record.__dict__["outcome"] == "iteration_failed"
    assert error_record.__dict__["error_code"] == "processing_worker_iteration_failed"
    assert error_record.__dict__["exception_type"] == "RuntimeError"
    assert error_record.__dict__["exception_trace"][0]["frames"]
    assert "secret or document content" not in caplog.text


@pytest.mark.asyncio
async def test_worker_waits_for_active_operation_after_signal_before_disposing_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    handlers: dict[signal.Signals, object] = {}
    operation_started = asyncio.Event()
    finish_operation = asyncio.Event()
    events: list[str] = []

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        previous = handlers.get(signum, signal.SIG_DFL)
        handlers[signum] = handler
        return previous

    result = ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED)

    class GatedWorker:
        def __init__(self, **_kwargs: object) -> None:
            self.calls = 0

        async def run_once(self) -> ProcessingExecutionResult:
            self.calls += 1
            operation_started.set()
            await finish_operation.wait()
            events.append("operation_finished")
            return result

    worker_instance: GatedWorker | None = None

    def create_worker(**kwargs: object) -> GatedWorker:
        nonlocal worker_instance
        worker_instance = GatedWorker(**kwargs)
        return worker_instance

    async def dispose() -> None:
        events.append("engine_disposed")

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", set_signal_handler)
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", create_worker)
    monkeypatch.setattr(processing_module, "dispose_database_engine", dispose)

    run_task = asyncio.create_task(processing_module.run_worker())
    await operation_started.wait()

    handler = handlers[signal.SIGTERM]
    assert callable(handler)
    handler(signal.SIGTERM, None)
    await asyncio.sleep(0)

    assert worker_instance is not None
    assert worker_instance.calls == 1
    assert events == []

    finish_operation.set()
    await run_task

    assert worker_instance.calls == 1
    assert events == ["operation_finished", "engine_disposed"]


@pytest.mark.asyncio
async def test_successful_operations_claim_again_without_poll_delay() -> None:
    shutdown_event = asyncio.Event()
    results = [
        ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED),
        ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED),
    ]

    class AvailableWorkWorker:
        def __init__(self) -> None:
            self.calls = 0

        async def run_once(self) -> ProcessingExecutionResult | None:
            self.calls += 1
            if self.calls <= len(results):
                return results[self.calls - 1]
            shutdown_event.set()
            return None

    worker = AvailableWorkWorker()

    await asyncio.wait_for(
        processing_module._run_worker_loop(
            worker,  # type: ignore[arg-type]
            shutdown_event,
            worker_id="worker-test",
            poll_interval_seconds=60,
        ),
        timeout=1,
    )

    assert worker.calls == 3


@pytest.mark.asyncio
async def test_worker_restores_registered_handler_and_disposes_after_registration_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    original_sigint_handler = Mock()
    signal_calls: list[tuple[signal.Signals, object]] = []
    disposal = AsyncMock()

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        signal_calls.append((signum, handler))
        if signum == signal.SIGTERM:
            raise RuntimeError("signal registration failed")
        return original_sigint_handler

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", set_signal_handler)
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)

    with pytest.raises(RuntimeError, match="signal registration failed"):
        await processing_module.run_worker()

    assert [signum for signum, _handler in signal_calls] == [
        signal.SIGINT,
        signal.SIGTERM,
        signal.SIGINT,
    ]
    assert signal_calls[-1][1] is original_sigint_handler
    disposal.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_failure_remains_primary_when_restoration_and_shutdown_logging_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    original_handlers = {
        signal.SIGINT: Mock(name="original_sigint_handler"),
        signal.SIGTERM: Mock(name="original_sigterm_handler"),
    }
    restoration_error = RuntimeError("signal restoration failed")
    shutdown_logging_error = ValueError("shutdown logging failed")
    worker_error = LookupError("worker startup failed")
    restoration_attempts: list[signal.Signals] = []
    disposal = AsyncMock()

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        if handler is original_handlers[signum]:
            restoration_attempts.append(signum)
            raise restoration_error
        return original_handlers[signum]

    async def fail_worker_loop(*_args: object, **_kwargs: object) -> None:
        raise worker_error

    def log_info(message: str, **_kwargs: object) -> None:
        if message == "Processing worker stopped":
            raise shutdown_logging_error

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", set_signal_handler)
    monkeypatch.setattr(processing_module, "_run_worker_loop", fail_worker_loop)
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)
    monkeypatch.setattr(processing_module.logger, "info", log_info)

    with pytest.raises(LookupError) as error_info:
        await processing_module.run_worker()

    assert error_info.value is worker_error
    assert restoration_attempts == [signal.SIGINT, signal.SIGTERM]
    assert any("restoring SIGINT" in note for note in worker_error.__notes__)
    assert any("logging worker shutdown" in note for note in worker_error.__notes__)
    disposal.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_propagates_database_disposal_failure_after_successful_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    disposal_error = RuntimeError("database disposal failed")
    disposal = AsyncMock(side_effect=disposal_error)

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr(
        "backend.app.workers.processing.signal.signal",
        Mock(return_value=signal.SIG_DFL),
    )
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", Mock())
    monkeypatch.setattr(processing_module, "_run_worker_loop", AsyncMock())
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)

    with pytest.raises(RuntimeError, match="database disposal failed") as error_info:
        await processing_module.run_worker()

    assert error_info.value is disposal_error
    disposal.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_failure_remains_primary_when_database_disposal_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    worker_error = LookupError("worker execution failed")
    disposal_error = RuntimeError("database disposal failed")
    disposal = AsyncMock(side_effect=disposal_error)

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr(
        "backend.app.workers.processing.signal.signal",
        Mock(return_value=signal.SIG_DFL),
    )
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", Mock())
    monkeypatch.setattr(processing_module, "_run_worker_loop", AsyncMock(side_effect=worker_error))
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)

    with pytest.raises(LookupError, match="worker execution failed") as error_info:
        await processing_module.run_worker()

    assert error_info.value is worker_error
    assert any(
        "disposing the database engine (RuntimeError)" in note for note in worker_error.__notes__
    )
    disposal.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_propagates_multiple_restoration_failures_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    original_handlers = {
        signal.SIGINT: Mock(name="original_sigint_handler"),
        signal.SIGTERM: Mock(name="original_sigterm_handler"),
    }
    restoration_errors = {
        signal.SIGINT: RuntimeError("SIGINT restoration failed"),
        signal.SIGTERM: ValueError("SIGTERM restoration failed"),
    }
    restoration_attempts: list[signal.Signals] = []
    disposal = AsyncMock()

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        if handler is original_handlers[signum]:
            restoration_attempts.append(signum)
            raise restoration_errors[signum]
        return original_handlers[signum]

    class SignalStoppingWorker:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def run_once(self) -> ProcessingExecutionResult:
            handler = installed_handlers[signal.SIGTERM]
            assert callable(handler)
            handler(signal.SIGTERM, None)
            await asyncio.sleep(0)
            return ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED)

    installed_handlers: dict[signal.Signals, object] = {}

    def install_and_track_handler(signum: signal.Signals, handler: object) -> object:
        previous_handler = set_signal_handler(signum, handler)
        if handler is not original_handlers[signum]:
            installed_handlers[signum] = handler
        return previous_handler

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", install_and_track_handler)
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", SignalStoppingWorker)
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)

    with pytest.raises(BaseExceptionGroup) as error_info:
        await processing_module.run_worker()

    assert restoration_attempts == [signal.SIGINT, signal.SIGTERM]
    assert error_info.value.exceptions == (
        restoration_errors[signal.SIGINT],
        restoration_errors[signal.SIGTERM],
    )
    disposal.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_disposes_engine_and_restores_all_handlers_after_restoration_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    original_handlers = {
        signal.SIGINT: Mock(name="original_sigint_handler"),
        signal.SIGTERM: Mock(name="original_sigterm_handler"),
    }
    installed_handlers: dict[signal.Signals, object] = {}
    restoration_attempts: list[signal.Signals] = []
    disposal = AsyncMock()
    restoration_error = RuntimeError("signal restoration failed")

    def set_signal_handler(signum: signal.Signals, handler: object) -> object:
        if handler is original_handlers[signum]:
            restoration_attempts.append(signum)
            if signum == signal.SIGINT:
                raise restoration_error
        previous = original_handlers[signum]
        installed_handlers[signum] = handler
        return previous

    class SignalStoppingWorker:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def run_once(self) -> ProcessingExecutionResult:
            handler = installed_handlers[signal.SIGTERM]
            assert callable(handler)
            handler(signal.SIGTERM, None)
            await asyncio.sleep(0)
            return ProcessingExecutionResult(uuid4(), ProcessingExecutionOutcome.COMPLETED)

    monkeypatch.setattr(processing_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(processing_module, "configure_logging", Mock())
    monkeypatch.setattr("backend.app.workers.processing.signal.signal", set_signal_handler)
    monkeypatch.setattr(processing_module, "ProcessingOperationWorker", SignalStoppingWorker)
    monkeypatch.setattr(processing_module, "dispose_database_engine", disposal)

    with pytest.raises(RuntimeError, match="signal restoration failed") as error_info:
        await processing_module.run_worker()

    assert restoration_attempts == [signal.SIGINT, signal.SIGTERM]
    assert error_info.value is restoration_error
    disposal.assert_awaited_once()


async def test_every_heartbeat_reports_whether_the_volumes_of_the_worker_have_space(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = build_settings().model_copy(
        update={"storage_local_path": str(tmp_path), "worker_heartbeat_interval_seconds": 0}
    )
    free = {str(tmp_path): settings.storage_min_free_bytes + 1}
    reports: list[bool] = []

    def measure(path: object) -> VolumeSpace:
        if len(reports) == 2:
            raise OSError("the volume is gone")
        temporary_free = settings.temporary_min_free_bytes + (1 if not reports else 0)
        return VolumeSpace(total_bytes=1, free_bytes=free.get(str(path), temporary_free))

    async def heartbeat(*_args: object, has_free_space: bool, **_options: object) -> None:
        reports.append(has_free_space)
        if len(reports) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(disk_capacity, "measure_volume", measure)
    monkeypatch.setattr(processing_module, "heartbeat_worker", heartbeat)
    with pytest.raises(asyncio.CancelledError):
        await processing_module._worker_heartbeat_loop("worker", asyncio.Event(), settings=settings)

    assert reports == [True, False, False]
