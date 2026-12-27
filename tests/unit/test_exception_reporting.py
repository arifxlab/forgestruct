import ast
import io
import json
import logging
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import _SAFE_EVENTS, JsonFormatter
from backend.app.models.enums import FileRegistrationStatus
from backend.app.services import file_registration_worker as registration_module
from backend.app.services.file_registration_failure import RegistrationFailureResult
from backend.app.services.file_registration_worker import FileRegistrationWorker
from backend.app.services.processing_operation_worker import ProcessingOperationExecutionError
from backend.app.services.registration_claim import RegistrationClaim

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_SECRET = "password=private-value; document contents"


def _raise_from_database() -> None:
    raise ConnectionError(_SECRET)


def _raise_with_suppressed_cause() -> None:
    try:
        _raise_from_database()
    except ConnectionError:
        raise ProcessingOperationExecutionError(uuid4()) from None


def _capture(function: Callable[[], None]) -> Exception:
    try:
        function()
    except Exception as error:
        return error
    raise AssertionError("The function did not raise.")


def test_description_locates_the_failure_without_its_message() -> None:
    description = describe_exception(_capture(_raise_from_database))

    assert description["exception_type"] == "ConnectionError"
    innermost = description["exception_trace"][0]["frames"][-1]
    assert innermost.startswith("tests/unit/test_exception_reporting.py:")
    assert innermost.endswith(" in _raise_from_database")
    assert "private-value" not in json.dumps(description)


def test_description_includes_a_suppressed_cause() -> None:
    description = describe_exception(_capture(_raise_with_suppressed_cause))

    assert [entry["type"] for entry in description["exception_trace"]] == [
        "ProcessingOperationExecutionError",
        "ConnectionError",
    ]


def test_description_bounds_deep_recursion() -> None:
    def recurse() -> None:
        recurse()

    description = describe_exception(_capture(recurse))

    assert len(description["exception_trace"][0]["frames"]) <= 30


def test_description_ends_when_exceptions_refer_to_each_other() -> None:
    first, second = RuntimeError(_SECRET), ValueError(_SECRET)
    first.__cause__, second.__cause__ = second, first

    description = describe_exception(first)

    assert [entry["type"] for entry in description["exception_trace"]] == [
        "RuntimeError",
        "ValueError",
    ]


def test_logged_exceptions_keep_their_trace_but_not_their_message() -> None:
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(JsonFormatter())
    logger = logging.Logger("forgestruct.test")
    logger.addHandler(handler)

    try:
        _raise_from_database()
    except ConnectionError:
        logger.exception(
            "Iteration failed", extra={"event": "registration_worker_iteration_failed"}
        )

    payload = json.loads(output.getvalue())
    assert payload["exception_type"] == "ConnectionError"
    assert payload["exception_trace"][0]["frames"][-1].endswith(" in _raise_from_database")
    assert "private-value" not in output.getvalue()


def test_every_logged_event_name_survives_formatting() -> None:
    logged_events: set[str] = set()
    for folder in ("backend", "scripts"):
        for path in (_REPOSITORY_ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.keyword) and node.arg == "extra"):
                    continue
                for dictionary in ast.walk(node.value):
                    if not isinstance(dictionary, ast.Dict):
                        continue
                    for key, value in zip(dictionary.keys, dictionary.values, strict=True):
                        if (
                            isinstance(key, ast.Constant)
                            and key.value == "event"
                            and isinstance(value, ast.Constant)
                        ):
                            logged_events.add(value.value)

    assert "http_request_completed" in logged_events
    assert logged_events - _SAFE_EVENTS == set()


@pytest.mark.asyncio
async def test_failed_registration_attempt_logs_the_original_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    staging, storage = AsyncMock(), AsyncMock()
    staging.inspect_with_intent.side_effect = PermissionError(_SECRET)
    storage.inspect_with_intent.return_value = None
    transition = AsyncMock(
        return_value=Mock(spec=RegistrationFailureResult, status=FileRegistrationStatus.RETRY_WAIT)
    )
    monkeypatch.setattr(registration_module, "transition_registration_failure", transition)
    claim = Mock(spec=RegistrationClaim, operation_id=uuid4(), staging_key="staged")
    worker = FileRegistrationWorker(
        session_factory=MagicMock(),
        staging=staging,
        storage=storage,
        settings=get_settings(),
        worker_id="worker-test",
    )

    with caplog.at_level(logging.WARNING):
        await worker.process_claim(claim)

    record = next(
        record
        for record in caplog.records
        if getattr(record, "event", None) == "registration_operation_attempt_failed"
    )
    assert record.operation_id == str(claim.operation_id)
    assert record.error_code == "staging_inspection_failed"
    assert [entry["type"] for entry in record.exception_trace] == [
        "_RegistrationProcessingError",
        "PermissionError",
    ]
    assert "private-value" not in caplog.text
