import pytest
from backend.app.models.enums import FileRegistrationStatus
from backend.app.services.file_registration_failure import (
    RegistrationFailureConfigurationError,
    RegistrationFailureDisposition,
    _calculate_retry_delay,
    _validate_failure_input,
)


@pytest.mark.parametrize(
    ("attempt_count", "expected"),
    [
        (1, 5.0),
        (2, 10.0),
        (3, 20.0),
        (4, 40.0),
        (5, 80.0),
    ],
)
def test_exponential_backoff_without_jitter(
    attempt_count: int,
    expected: float,
) -> None:
    delay = _calculate_retry_delay(
        attempt_count=attempt_count,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.0,
    )

    assert delay == expected


def test_retry_delay_respects_maximum_cap() -> None:
    delay = _calculate_retry_delay(
        attempt_count=10,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.0,
    )

    assert delay == 900.0


def test_retry_jitter_does_not_exceed_maximum_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.app.services.file_registration_failure.random.uniform",
        lambda lower, upper: upper,
    )

    delay = _calculate_retry_delay(
        attempt_count=10,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
    )

    assert delay == 900.0


def test_retry_jitter_uses_lower_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.app.services.file_registration_failure.random.uniform",
        lambda lower, upper: lower,
    )

    delay = _calculate_retry_delay(
        attempt_count=2,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
    )

    assert delay == 8.0


def test_valid_failure_input_is_normalized() -> None:
    error_code, error_message = _validate_failure_input(
        disposition=RegistrationFailureDisposition.RETRYABLE,
        error_code="  STORAGE_UNAVAILABLE  ",
        error_message="  Temporary storage outage.  ",
        max_attempts=8,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
    )

    assert error_code == "STORAGE_UNAVAILABLE"
    assert error_message == "Temporary storage outage."


def test_error_message_is_bounded() -> None:
    _, error_message = _validate_failure_input(
        disposition=RegistrationFailureDisposition.PERMANENT,
        error_code="INVALID_METADATA",
        error_message="x" * 3000,
        max_attempts=8,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
    )

    assert len(error_message) == 2000


@pytest.mark.parametrize(
    "disposition",
    ["retryable", "permanent", "integrity", "unknown"],
)
def test_string_disposition_is_rejected(
    disposition: str,
) -> None:
    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(
            disposition=disposition,  # type: ignore[arg-type]
            error_code="TEST_ERROR",
            error_message="Test failure",
            max_attempts=8,
            initial_delay_seconds=5,
            backoff_multiplier=2.0,
            max_delay_seconds=900,
            jitter_ratio=0.2,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("error_code", ""),
        ("error_code", " " * 5),
        ("error_code", "x" * 101),
        ("error_message", ""),
        ("error_message", " " * 5),
    ],
)
def test_invalid_diagnostics_are_rejected(
    field: str,
    value: str,
) -> None:
    arguments = {
        "disposition": RegistrationFailureDisposition.RETRYABLE,
        "error_code": "TEST_ERROR",
        "error_message": "Test failure",
        "max_attempts": 8,
        "initial_delay_seconds": 5,
        "backoff_multiplier": 2.0,
        "max_delay_seconds": 900,
        "jitter_ratio": 0.2,
    }
    arguments[field] = value

    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(**arguments)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_attempts", 0),
        ("max_attempts", -1),
        ("max_attempts", True),
        ("initial_delay_seconds", 0),
        ("initial_delay_seconds", -1),
        ("initial_delay_seconds", True),
        ("max_delay_seconds", 0),
        ("max_delay_seconds", -1),
        ("max_delay_seconds", True),
    ],
)
def test_invalid_integer_configuration_is_rejected(
    field: str,
    value: int,
) -> None:
    arguments = {
        "disposition": RegistrationFailureDisposition.RETRYABLE,
        "error_code": "TEST_ERROR",
        "error_message": "Test failure",
        "max_attempts": 8,
        "initial_delay_seconds": 5,
        "backoff_multiplier": 2.0,
        "max_delay_seconds": 900,
        "jitter_ratio": 0.2,
    }
    arguments[field] = value

    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(**arguments)  # type: ignore[arg-type]


def test_maximum_delay_cannot_be_less_than_initial_delay() -> None:
    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(
            disposition=RegistrationFailureDisposition.RETRYABLE,
            error_code="TEST_ERROR",
            error_message="Test failure",
            max_attempts=8,
            initial_delay_seconds=10,
            backoff_multiplier=2.0,
            max_delay_seconds=5,
            jitter_ratio=0.2,
        )


@pytest.mark.parametrize("multiplier", [0.5, 0.0, -1.0, True])
def test_invalid_backoff_multiplier_is_rejected(
    multiplier: float,
) -> None:
    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(
            disposition=RegistrationFailureDisposition.RETRYABLE,
            error_code="TEST_ERROR",
            error_message="Test failure",
            max_attempts=8,
            initial_delay_seconds=5,
            backoff_multiplier=multiplier,
            max_delay_seconds=900,
            jitter_ratio=0.2,
        )


@pytest.mark.parametrize("jitter", [-0.1, 1.1, True])
def test_invalid_jitter_ratio_is_rejected(
    jitter: float,
) -> None:
    with pytest.raises(RegistrationFailureConfigurationError):
        _validate_failure_input(
            disposition=RegistrationFailureDisposition.RETRYABLE,
            error_code="TEST_ERROR",
            error_message="Test failure",
            max_attempts=8,
            initial_delay_seconds=5,
            backoff_multiplier=2.0,
            max_delay_seconds=900,
            jitter_ratio=jitter,
        )


def test_all_failure_dispositions_are_explicit() -> None:
    assert set(RegistrationFailureDisposition) == {
        RegistrationFailureDisposition.RETRYABLE,
        RegistrationFailureDisposition.PERMANENT,
        RegistrationFailureDisposition.INTEGRITY,
        RegistrationFailureDisposition.DEFERRED,
    }


def test_terminal_statuses_are_not_failure_dispositions() -> None:
    assert FileRegistrationStatus.COMPLETED not in {
        FileRegistrationStatus.FAILED,
        FileRegistrationStatus.NEEDS_ATTENTION,
    }
