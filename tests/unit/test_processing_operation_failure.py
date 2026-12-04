import pytest
from backend.app.models.enums import ProcessingOperationStatus
from backend.app.services.processing_operation_failure import (
    ProcessingFailureConfigurationError,
    ProcessingFailureDisposition,
    _validate_failure_input,
    calculate_processing_retry_delay,
)


@pytest.mark.parametrize(
    ("attempt_count", "expected"),
    [(1, 5.0), (2, 10.0), (3, 20.0), (4, 40.0), (5, 80.0)],
)
def test_exponential_backoff_grows_by_attempt(
    attempt_count: int,
    expected: float,
) -> None:
    delay = calculate_processing_retry_delay(
        attempt_count=attempt_count,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.0,
        random_sample=0.5,
    )

    assert delay == expected


def test_retry_delay_respects_maximum_cap() -> None:
    delay = calculate_processing_retry_delay(
        attempt_count=10,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.0,
        random_sample=0.5,
    )

    assert delay == 900.0


@pytest.mark.parametrize(("random_sample", "expected"), [(0.0, 8.0), (1.0, 12.0)])
def test_retry_jitter_stays_within_configured_bounds(
    random_sample: float,
    expected: float,
) -> None:
    delay = calculate_processing_retry_delay(
        attempt_count=2,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
        random_sample=random_sample,
    )

    assert delay == expected


def test_retry_jitter_cannot_exceed_maximum_cap() -> None:
    delay = calculate_processing_retry_delay(
        attempt_count=10,
        initial_delay_seconds=5,
        backoff_multiplier=2.0,
        max_delay_seconds=900,
        jitter_ratio=0.2,
        random_sample=1.0,
    )

    assert delay == 900.0


@pytest.mark.parametrize("attempt_count", [0, -1, True])
def test_retry_delay_rejects_invalid_attempt_counts(attempt_count: int) -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        calculate_processing_retry_delay(
            attempt_count=attempt_count,
            initial_delay_seconds=5,
            backoff_multiplier=2.0,
            max_delay_seconds=900,
            jitter_ratio=0.2,
            random_sample=0.5,
        )


@pytest.mark.parametrize("multiplier", [0.5, float("inf"), float("nan"), True])
def test_retry_delay_rejects_invalid_backoff_multiplier(multiplier: float) -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        calculate_processing_retry_delay(
            attempt_count=1,
            initial_delay_seconds=5,
            backoff_multiplier=multiplier,
            max_delay_seconds=900,
            jitter_ratio=0.2,
            random_sample=0.5,
        )


@pytest.mark.parametrize("jitter_ratio", [-0.1, 1.1, float("nan"), True])
def test_retry_delay_rejects_invalid_jitter_ratio(jitter_ratio: float) -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        calculate_processing_retry_delay(
            attempt_count=1,
            initial_delay_seconds=5,
            backoff_multiplier=2.0,
            max_delay_seconds=900,
            jitter_ratio=jitter_ratio,
            random_sample=0.5,
        )


@pytest.mark.parametrize("random_sample", [-0.1, 1.1, float("nan"), True])
def test_retry_delay_rejects_invalid_random_sample(random_sample: float) -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        calculate_processing_retry_delay(
            attempt_count=1,
            initial_delay_seconds=5,
            backoff_multiplier=2.0,
            max_delay_seconds=900,
            jitter_ratio=0.2,
            random_sample=random_sample,
        )


def test_maximum_retry_delay_cannot_be_less_than_initial_delay() -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        calculate_processing_retry_delay(
            attempt_count=1,
            initial_delay_seconds=10,
            backoff_multiplier=2.0,
            max_delay_seconds=5,
            jitter_ratio=0.2,
            random_sample=0.5,
        )


def test_failure_dispositions_are_explicit() -> None:
    assert set(ProcessingFailureDisposition) == {
        ProcessingFailureDisposition.RETRYABLE,
        ProcessingFailureDisposition.PERMANENT,
        ProcessingFailureDisposition.INTEGRITY,
    }


def test_failure_input_is_normalized() -> None:
    error_code, error_message = _validate_failure_input(
        disposition=ProcessingFailureDisposition.RETRYABLE,
        error_code="  STORAGE_UNAVAILABLE  ",
        error_message="  Temporary storage outage.  ",
        max_attempts=8,
    )

    assert error_code == "STORAGE_UNAVAILABLE"
    assert error_message == "Temporary storage outage."


@pytest.mark.parametrize(
    ("error_code", "error_message"),
    [
        ("", "Failure"),
        ("lowercase", "Failure"),
        ("INVALID-CODE", "Failure"),
        ("X" * 101, "Failure"),
        ("VALID_CODE", ""),
        ("VALID_CODE", "x" * 501),
        ("VALID_CODE", "Failure\nwith details"),
        ("VALID_CODE", "Request failed: password=secret-value"),
        ("VALID_CODE", "Request failed for user@example.com"),
    ],
)
def test_failure_input_rejects_invalid_or_sensitive_diagnostics(
    error_code: str,
    error_message: str,
) -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        _validate_failure_input(
            disposition=ProcessingFailureDisposition.PERMANENT,
            error_code=error_code,
            error_message=error_message,
            max_attempts=8,
        )


def test_failure_input_rejects_unknown_disposition() -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        _validate_failure_input(
            disposition="retryable",  # type: ignore[arg-type]
            error_code="FAILED",
            error_message="Processing failed.",
            max_attempts=8,
        )


def test_failure_input_rejects_invalid_max_attempts() -> None:
    with pytest.raises(ProcessingFailureConfigurationError):
        _validate_failure_input(
            disposition=ProcessingFailureDisposition.RETRYABLE,
            error_code="FAILED",
            error_message="Processing failed.",
            max_attempts=True,
        )


def test_processing_status_enum_includes_failure_transitions() -> None:
    assert ProcessingOperationStatus.RETRY_WAIT.value == "retry_wait"
    assert ProcessingOperationStatus.FAILED.value == "failed"
    assert ProcessingOperationStatus.NEEDS_ATTENTION.value == "needs_attention"
