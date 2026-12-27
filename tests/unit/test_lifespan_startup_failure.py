import asyncio
import json
import logging
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from backend.app.core import lifespan as lifespan_module
from backend.app.core.config import Settings
from backend.app.core.logging import JsonFormatter
from backend.app.services import (
    csv_extraction,
    docx_extraction,
    transformation_process,
    txt_extraction,
    xlsx_extraction,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient

START_FUNCTIONS = (
    "start_csv_parser_executions",
    "start_docx_parser_executions",
    "start_xlsx_parser_executions",
    "start_txt_parser_executions",
    "start_transformation_process_executions",
)
CLEANUP_FUNCTIONS = (
    "shutdown_pdf_parser_executions",
    "shutdown_csv_parser_executions",
    "shutdown_docx_parser_executions",
    "shutdown_xlsx_parser_executions",
    "shutdown_txt_parser_executions",
    "shutdown_transformation_process_executions",
    "close_redis_connection",
    "dispose_database_engine",
)


class StartupError(Exception):
    """The original startup failure."""


class CleanupError(Exception):
    """A failure raised while cleaning up."""


def _raise_startup_error(*args: object, **kwargs: object) -> None:
    raise StartupError("startup failed")


def _fail_function(name: str) -> Callable[[pytest.MonkeyPatch], None]:
    return lambda monkeypatch: monkeypatch.setattr(lifespan_module, name, _raise_startup_error)


def _fail_semaphore(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifespan_module, "asyncio", SimpleNamespace(Semaphore=_raise_startup_error))


def _fail_startup_log(monkeypatch: pytest.MonkeyPatch) -> None:
    def info(message: str, **kwargs: object) -> None:
        if message == "Application startup initiated":
            raise StartupError("startup failed")

    monkeypatch.setattr(lifespan_module, "logger", Mock(info=info))


STARTUP_STAGES = {
    **{name: _fail_function(name) for name in START_FUNCTIONS},
    "configure_logging": _fail_function("configure_logging"),
    "login_semaphore": _fail_semaphore,
    "startup_log": _fail_startup_log,
}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings = Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        processing_pdf_shutdown_drain_seconds=0.25,
    )
    monkeypatch.setattr(lifespan_module, "get_settings", Mock(return_value=settings))
    monkeypatch.setattr(lifespan_module, "configure_logging", Mock())
    return settings


@pytest.fixture
def cleanups(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> list[tuple[str, object]]:
    """Replace each cleanup with a recorder of its name and arguments."""

    calls: list[tuple[str, object]] = []

    def recorder(name: str) -> Callable[..., object]:
        async def cleanup(*args: object) -> int:
            calls.append((name, args))
            return 0

        return cleanup

    for name in CLEANUP_FUNCTIONS:
        monkeypatch.setattr(lifespan_module, name, recorder(name))
    return calls


async def _enter_lifespan() -> None:
    async with lifespan_module.lifespan(FastAPI()):
        pytest.fail("The application must not start.")


@pytest.mark.parametrize("stage", STARTUP_STAGES)
async def test_startup_failure_cleans_up_every_service_in_shutdown_order(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]], stage: str
) -> None:
    STARTUP_STAGES[stage](monkeypatch)

    with pytest.raises(StartupError, match="startup failed"):
        await _enter_lifespan()

    drain = (0.25,)
    assert cleanups == [
        (name, drain if name.startswith("shutdown_") else ()) for name in CLEANUP_FUNCTIONS
    ]


@pytest.mark.parametrize("failed_start", START_FUNCTIONS)
async def test_startup_stops_at_the_first_failure(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]], failed_start: str
) -> None:
    started: list[str] = []
    for name in START_FUNCTIONS:
        monkeypatch.setattr(lifespan_module, name, lambda name=name: started.append(name))
    monkeypatch.setattr(lifespan_module, failed_start, _raise_startup_error)

    with pytest.raises(StartupError):
        await _enter_lifespan()

    assert started == list(START_FUNCTIONS[: START_FUNCTIONS.index(failed_start)])


async def test_settings_failure_starts_and_cleans_up_nothing(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]]
) -> None:
    start = Mock()
    monkeypatch.setattr(lifespan_module, "start_csv_parser_executions", start)
    monkeypatch.setattr(lifespan_module, "get_settings", _raise_startup_error)

    with pytest.raises(StartupError):
        await _enter_lifespan()

    start.assert_not_called()
    assert cleanups == []


@pytest.mark.parametrize("failed_cleanup", CLEANUP_FUNCTIONS)
async def test_cleanup_failure_does_not_mask_the_startup_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cleanups: list[tuple[str, object]],
    failed_cleanup: str,
) -> None:
    async def fail(*args: object) -> None:
        cleanups.append((failed_cleanup, args))
        raise CleanupError("cleanup failed")

    monkeypatch.setattr(lifespan_module, failed_cleanup, fail)
    _fail_function("configure_logging")(monkeypatch)

    with (
        caplog.at_level(logging.ERROR, logger=lifespan_module.__name__),
        pytest.raises(StartupError),
    ):
        await _enter_lifespan()

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)
    (record,) = caplog.records
    payload = json.loads(JsonFormatter().format(record))
    assert payload["event"] == "application_startup_cleanup_failed"
    assert payload["exception_type"] == "CleanupError"


def _logged_cleanup_failures(caplog: pytest.LogCaptureFixture) -> list[str]:
    payloads = [json.loads(JsonFormatter().format(record)) for record in caplog.records]
    assert {payload["event"] for payload in payloads} <= {"application_startup_cleanup_failed"}
    return [payload["exception_type"] for payload in payloads]


@pytest.mark.parametrize("cancelled_cleanup", CLEANUP_FUNCTIONS)
async def test_cancelled_cleanup_does_not_mask_the_startup_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cleanups: list[tuple[str, object]],
    cancelled_cleanup: str,
) -> None:
    async def cancel(*args: object) -> None:
        cleanups.append((cancelled_cleanup, args))
        raise asyncio.CancelledError

    monkeypatch.setattr(lifespan_module, cancelled_cleanup, cancel)
    _fail_function("configure_logging")(monkeypatch)

    with (
        caplog.at_level(logging.ERROR, logger=lifespan_module.__name__),
        pytest.raises(StartupError, match="startup failed"),
    ):
        await _enter_lifespan()

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)
    assert _logged_cleanup_failures(caplog) == ["CancelledError"]


async def test_cancelling_the_startup_task_during_cleanup_keeps_the_startup_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cleanups: list[tuple[str, object]],
) -> None:
    draining = asyncio.Event()

    async def drain_until_cancelled(*args: object) -> None:
        cleanups.append(("shutdown_pdf_parser_executions", args))
        draining.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(lifespan_module, "shutdown_pdf_parser_executions", drain_until_cancelled)
    _fail_function("configure_logging")(monkeypatch)

    with caplog.at_level(logging.ERROR, logger=lifespan_module.__name__):
        startup = asyncio.create_task(_enter_lifespan())
        await asyncio.wait_for(draining.wait(), timeout=5)
        startup.cancel()
        with pytest.raises(StartupError, match="startup failed"):
            await asyncio.wait_for(startup, timeout=5)

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)
    assert _logged_cleanup_failures(caplog) == ["CancelledError"]


async def test_repeated_cleanup_failures_keep_the_startup_error_and_are_all_logged(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cleanups: list[tuple[str, object]],
) -> None:
    startup_error = StartupError("startup failed")
    # Every cleanup fails, and cancellation is mixed with ordinary errors.
    errors = [
        asyncio.CancelledError("private detail") if index % 3 == 0 else CleanupError("private")
        for index in range(len(CLEANUP_FUNCTIONS))
    ]

    def fail_with(name: str, error: BaseException) -> Callable[..., object]:
        async def fail(*args: object) -> None:
            cleanups.append((name, args))
            raise error

        return fail

    for name, error in zip(CLEANUP_FUNCTIONS, errors, strict=True):
        monkeypatch.setattr(lifespan_module, name, fail_with(name, error))
    monkeypatch.setattr(lifespan_module, "configure_logging", Mock(side_effect=startup_error))

    with (
        caplog.at_level(logging.ERROR, logger=lifespan_module.__name__),
        pytest.raises(StartupError) as caught,
    ):
        await _enter_lifespan()

    assert caught.value is startup_error
    assert startup_error.__cause__ is None
    assert startup_error.__context__ is None
    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)
    assert _logged_cleanup_failures(caplog) == [type(error).__name__ for error in errors]
    assert "private" not in "".join(JsonFormatter().format(record) for record in caplog.records)
    assert "private" not in caplog.text


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
async def test_a_request_to_exit_during_cleanup_is_not_suppressed(
    monkeypatch: pytest.MonkeyPatch,
    cleanups: list[tuple[str, object]],
    interrupt: type[BaseException],
) -> None:
    async def exit_process(*args: object) -> None:
        raise interrupt

    monkeypatch.setattr(lifespan_module, "close_redis_connection", exit_process)
    _fail_function("configure_logging")(monkeypatch)

    with pytest.raises(interrupt):
        await _enter_lifespan()


async def test_failed_startup_closes_real_admission_and_a_later_startup_reopens_it(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    def accepting() -> list[bool]:
        return [
            csv_extraction._CSV_PARSER_ACCEPTING,
            docx_extraction._DOCX_PARSER_ACCEPTING,
            xlsx_extraction._PARSER_ACCEPTING,
            txt_extraction._TXT_PARSER_ACCEPTING,
            transformation_process._ACCEPTING,
        ]

    async def close() -> None:
        """Leave the shared Redis client and database engine to other tests."""

    monkeypatch.setattr(lifespan_module, "close_redis_connection", close)
    monkeypatch.setattr(lifespan_module, "dispose_database_engine", close)

    def partly_start_xlsx() -> None:
        xlsx_extraction.start_xlsx_parser_executions()
        _raise_startup_error()

    # XLSX opens admission and then fails, so TXT and transformations never start.
    with monkeypatch.context() as patch:
        patch.setattr(lifespan_module, "start_xlsx_parser_executions", partly_start_xlsx)
        with pytest.raises(StartupError):
            await _enter_lifespan()
    assert accepting() == [False] * 5

    async with lifespan_module.lifespan(FastAPI()):
        assert accepting() == [True] * 5
    assert accepting() == [False] * 5


def test_server_receives_the_original_startup_error(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]]
) -> None:
    _fail_function("start_docx_parser_executions")(monkeypatch)

    with (
        pytest.raises(StartupError, match="startup failed"),
        TestClient(FastAPI(lifespan=lifespan_module.lifespan)),
    ):
        pytest.fail("The application must not start.")

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)


@pytest.mark.parametrize("failed_cleanup", CLEANUP_FUNCTIONS)
async def test_shutdown_runs_every_cleanup_and_reports_a_cleanup_failure(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]], failed_cleanup: str
) -> None:
    async def fail(*args: object) -> None:
        cleanups.append((failed_cleanup, args))
        raise CleanupError("cleanup failed")

    monkeypatch.setattr(lifespan_module, failed_cleanup, fail)

    with pytest.raises(CleanupError):
        async with lifespan_module.lifespan(FastAPI()):
            assert cleanups == []

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)


async def test_error_while_running_still_cleans_up(
    cleanups: list[tuple[str, object]],
) -> None:
    with pytest.raises(RuntimeError, match="application failed"):
        async with lifespan_module.lifespan(FastAPI()):
            raise RuntimeError("application failed")

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)


async def test_cancellation_during_normal_shutdown_still_propagates(
    monkeypatch: pytest.MonkeyPatch, cleanups: list[tuple[str, object]]
) -> None:
    async def cancel(*args: object) -> None:
        cleanups.append(("shutdown_pdf_parser_executions", args))
        raise asyncio.CancelledError

    monkeypatch.setattr(lifespan_module, "shutdown_pdf_parser_executions", cancel)

    with pytest.raises(asyncio.CancelledError):
        async with lifespan_module.lifespan(FastAPI()):
            pass

    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)


async def test_cancelling_the_running_application_still_propagates(
    cleanups: list[tuple[str, object]],
) -> None:
    running = asyncio.Event()

    async def run() -> None:
        async with lifespan_module.lifespan(FastAPI()):
            running.set()
            await asyncio.Event().wait()

    application = asyncio.create_task(run())
    await asyncio.wait_for(running.wait(), timeout=5)
    application.cancel()
    with pytest.raises(asyncio.CancelledError):
        await application

    assert application.cancelled()
    assert [name for name, _args in cleanups] == list(CLEANUP_FUNCTIONS)
