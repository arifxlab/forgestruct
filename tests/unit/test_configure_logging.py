import json
import logging
import warnings
from collections.abc import Iterator

import pytest
from backend.app.core.logging import configure_logging, get_logger


@pytest.fixture(autouse=True)
def restore_root_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    # Detach pytest's handlers so that configure_logging does not close them.
    root.handlers = []
    try:
        yield
    finally:
        root.handlers = handlers
        root.setLevel(level)
        logging.captureWarnings(False)


def test_application_logs_are_json_lines_at_the_configured_level(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("WARNING")
    logger = get_logger("forgestruct.test")

    logger.info("hidden", extra={"event": "application_startup"})
    logger.warning("private text", extra={"event": "application_shutdown"})

    (line,) = capsys.readouterr().out.splitlines()
    payload = json.loads(line)
    assert payload["event"] == "application_shutdown"
    assert payload["level"] == "WARNING"
    assert payload["logger"] == "forgestruct.test"
    assert "private text" not in line


def test_configuring_twice_does_not_duplicate_log_lines(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    configure_logging("INFO")

    get_logger("forgestruct.test").info("once", extra={"event": "application_startup"})

    assert len(capsys.readouterr().out.splitlines()) == 1


def test_python_warnings_use_the_application_log(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")

    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.warn("private warning text", stacklevel=1)

    captured = capsys.readouterr()
    assert json.loads(captured.out)["logger"] == "py.warnings"
    assert "private warning text" not in captured.out + captured.err


def test_unsupported_level_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported logging level: VERBOSE"):
        configure_logging("VERBOSE")
