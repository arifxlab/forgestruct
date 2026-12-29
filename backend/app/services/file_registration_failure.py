import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.logging import get_logger
from backend.app.models.enums import FileRegistrationStatus
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.services.registration_claim import RegistrationClaim

logger = get_logger(__name__)


class RegistrationFailureDisposition(StrEnum):
    """Explicit classification supplied by the registration worker."""

    RETRYABLE = "retryable"
    PERMANENT = "permanent"
    INTEGRITY = "integrity"
    # A service that the attempt needed was down. That says nothing about the file, so the
    # attempt is given back and the registration waits as long as it takes.
    DEFERRED = "deferred"


class RegistrationFailureConfigurationError(ValueError):
    """Raised when failure transition configuration or diagnostics are invalid."""


class RegistrationFailureTransactionError(RuntimeError):
    """Raised when the failure service does not own the session transaction."""


class RegistrationFailureLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns the registration lease."""


@dataclass(frozen=True, slots=True)
class RegistrationFailureResult:
    """Outcome of a fenced registration failure transition."""

    status: FileRegistrationStatus
    next_attempt_at: datetime | None


def _validate_failure_input(
    *,
    disposition: RegistrationFailureDisposition,
    error_code: str,
    error_message: str,
    max_attempts: int,
    initial_delay_seconds: int,
    backoff_multiplier: float,
    max_delay_seconds: int,
    jitter_ratio: float,
) -> tuple[str, str]:
    """Validate and normalize failure classification and diagnostics."""

    if not isinstance(disposition, RegistrationFailureDisposition):
        raise RegistrationFailureConfigurationError(
            "Failure disposition must be a RegistrationFailureDisposition."
        )

    if not isinstance(error_code, str) or not error_code.strip():
        raise RegistrationFailureConfigurationError(
            "Failure error code must be a non-empty string."
        )

    normalized_code = error_code.strip()

    if len(normalized_code) > 100:
        raise RegistrationFailureConfigurationError(
            "Failure error code must not exceed 100 characters."
        )

    if not isinstance(error_message, str) or not error_message.strip():
        raise RegistrationFailureConfigurationError(
            "Failure diagnostic message must be a non-empty string."
        )

    normalized_message = error_message.strip()[:2000]

    integer_settings = {
        "max_attempts": max_attempts,
        "initial_delay_seconds": initial_delay_seconds,
        "max_delay_seconds": max_delay_seconds,
    }

    for name, value in integer_settings.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise RegistrationFailureConfigurationError(f"{name} must be a positive integer.")

    if max_delay_seconds < initial_delay_seconds:
        raise RegistrationFailureConfigurationError(
            "Maximum retry delay must be greater than or equal to the initial delay."
        )

    if (
        not isinstance(backoff_multiplier, (int, float))
        or isinstance(backoff_multiplier, bool)
        or backoff_multiplier < 1
    ):
        raise RegistrationFailureConfigurationError(
            "Retry backoff multiplier must be a number greater than or equal to one."
        )

    if (
        not isinstance(jitter_ratio, (int, float))
        or isinstance(jitter_ratio, bool)
        or not 0 <= jitter_ratio <= 1
    ):
        raise RegistrationFailureConfigurationError(
            "Retry jitter ratio must be between zero and one."
        )

    return normalized_code, normalized_message


def _calculate_retry_delay(
    *,
    attempt_count: int,
    initial_delay_seconds: int,
    backoff_multiplier: float,
    max_delay_seconds: int,
    jitter_ratio: float,
) -> float:
    """Calculate capped exponential backoff with bounded random jitter."""

    base_delay = min(
        initial_delay_seconds * backoff_multiplier ** (attempt_count - 1),
        max_delay_seconds,
    )

    jitter_factor = random.uniform(
        1.0 - jitter_ratio,
        1.0 + jitter_ratio,
    )

    return min(base_delay * jitter_factor, max_delay_seconds)


async def transition_registration_failure(
    session: AsyncSession,
    claim: RegistrationClaim,
    *,
    disposition: RegistrationFailureDisposition,
    error_code: str,
    error_message: str,
    max_attempts: int,
    initial_delay_seconds: int,
    backoff_multiplier: float,
    max_delay_seconds: int,
    jitter_ratio: float,
    deferred_delay_seconds: int = 30,
) -> RegistrationFailureResult:
    """Apply a fenced failure transition to a registration operation."""

    if session.in_transaction():
        raise RegistrationFailureTransactionError(
            "Registration failure service requires ownership of the session transaction."
        )

    normalized_code, normalized_message = _validate_failure_input(
        disposition=disposition,
        error_code=error_code,
        error_message=error_message,
        max_attempts=max_attempts,
        initial_delay_seconds=initial_delay_seconds,
        backoff_multiplier=backoff_multiplier,
        max_delay_seconds=max_delay_seconds,
        jitter_ratio=jitter_ratio,
    )

    if disposition == RegistrationFailureDisposition.RETRYABLE:
        if claim.attempt_count >= max_attempts:
            target_status = FileRegistrationStatus.NEEDS_ATTENTION
            retry_delay = None
        else:
            target_status = FileRegistrationStatus.RETRY_WAIT
            retry_delay = _calculate_retry_delay(
                attempt_count=claim.attempt_count,
                initial_delay_seconds=initial_delay_seconds,
                backoff_multiplier=backoff_multiplier,
                max_delay_seconds=max_delay_seconds,
                jitter_ratio=jitter_ratio,
            )
    elif disposition == RegistrationFailureDisposition.DEFERRED:
        target_status = FileRegistrationStatus.RETRY_WAIT
        retry_delay = float(deferred_delay_seconds)
    elif disposition == RegistrationFailureDisposition.PERMANENT:
        target_status = FileRegistrationStatus.FAILED
        retry_delay = None
    else:
        target_status = FileRegistrationStatus.NEEDS_ATTENTION
        retry_delay = None

    values: dict[str, Any] = {
        "status": target_status,
        "lease_owner": None,
        "lease_expires_at": None,
        "next_attempt_at": (
            func.clock_timestamp() + timedelta(seconds=retry_delay)
            if retry_delay is not None
            else None
        ),
        "last_error_code": normalized_code,
        "last_error": normalized_message,
        "last_attempt_finished_at": func.clock_timestamp(),
    }
    if disposition == RegistrationFailureDisposition.DEFERRED:
        values["attempt_count"] = FileRegistrationOperation.attempt_count - 1

    async with session.begin():
        statement = (
            update(FileRegistrationOperation)
            .where(
                FileRegistrationOperation.id == claim.operation_id,
                FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING,
                FileRegistrationOperation.lease_generation == claim.lease_generation,
                FileRegistrationOperation.lease_owner == claim.lease_owner,
                FileRegistrationOperation.lease_expires_at > func.clock_timestamp(),
            )
            .values(**values)
            .returning(
                FileRegistrationOperation.status,
                FileRegistrationOperation.next_attempt_at,
            )
        )

        transitioned = (await session.execute(statement)).one_or_none()

        if transitioned is None:
            raise RegistrationFailureLeaseLostError(
                "Registration lease is expired or no longer owned by this worker."
            )

        result = RegistrationFailureResult(
            status=transitioned.status,
            next_attempt_at=transitioned.next_attempt_at,
        )

    logger.info(
        "Registration operation failure transition persisted",
        extra={
            "event": (
                "registration_retry_scheduled"
                if result.status == FileRegistrationStatus.RETRY_WAIT
                else "registration_operation_transitioned"
            ),
            "operation_id": claim.operation_id,
            "worker_id": claim.lease_owner,
            "outcome": result.status.value,
            "error_code": normalized_code,
            "next_attempt_at": result.next_attempt_at,
        },
    )
    return result
