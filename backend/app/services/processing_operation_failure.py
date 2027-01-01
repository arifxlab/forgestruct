"""Fenced failure transitions for durable processing operations."""

import math
import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionOutcome,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    ModernizationRun,
    ReconstructionJob,
    ReconstructionProject,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.reconstruction_workflow import (
    close_reconstruction_processing_operations,
)

logger = get_logger(__name__)

STORAGE_CAPACITY_UNAVAILABLE = "STORAGE_CAPACITY_UNAVAILABLE"


class ProcessingFailureDisposition(StrEnum):
    """Explicit classification supplied by the processing worker."""

    RETRYABLE = "retryable"
    PERMANENT = "permanent"
    INTEGRITY = "integrity"


class ProcessingFailureConfigurationError(ValueError):
    """Raised when failure classification or diagnostics are invalid."""


class ProcessingFailureTransactionError(RuntimeError):
    """Raised when the failure service does not own the session transaction."""


class ProcessingFailureLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns the processing lease."""


@dataclass(frozen=True, slots=True)
class ProcessingFailureResult:
    """Outcome of a fenced processing failure transition."""

    status: ProcessingOperationStatus
    next_attempt_at: datetime | None


_ERROR_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{0,99}\Z")
_SENSITIVE_DIAGNOSTIC_PATTERNS = (
    re.compile(
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|authorization|cookie)\b\s*[:=]\s*\S+"
    ),
    re.compile(r"(?i)\bbearer\s+\S+"),
    re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)
_MAX_ERROR_MESSAGE_LENGTH = 500


def _validate_failure_input(
    *,
    disposition: ProcessingFailureDisposition,
    error_code: str,
    error_message: str,
    max_attempts: int,
) -> tuple[str, str]:
    """Validate the worker classification and its safe, bounded diagnostics."""

    if not isinstance(disposition, ProcessingFailureDisposition):
        raise ProcessingFailureConfigurationError(
            "Failure disposition must be a ProcessingFailureDisposition."
        )

    if not isinstance(error_code, str):
        raise ProcessingFailureConfigurationError("Failure error code must be a string.")

    normalized_code = error_code.strip()
    if not _ERROR_CODE_PATTERN.fullmatch(normalized_code):
        raise ProcessingFailureConfigurationError(
            "Failure error code must use uppercase letters, digits, and underscores."
        )

    if not isinstance(error_message, str) or not error_message.strip():
        raise ProcessingFailureConfigurationError(
            "Failure diagnostic message must be a non-empty string."
        )

    normalized_message = error_message.strip()
    if len(normalized_message) > _MAX_ERROR_MESSAGE_LENGTH:
        raise ProcessingFailureConfigurationError(
            f"Failure diagnostic message must not exceed {_MAX_ERROR_MESSAGE_LENGTH} characters."
        )

    if any(ord(character) < 32 or ord(character) == 127 for character in normalized_message):
        raise ProcessingFailureConfigurationError(
            "Failure diagnostic message must not contain control characters."
        )

    if any(pattern.search(normalized_message) for pattern in _SENSITIVE_DIAGNOSTIC_PATTERNS):
        raise ProcessingFailureConfigurationError(
            "Failure diagnostic message must not contain secrets or personal data."
        )

    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or max_attempts <= 0:
        raise ProcessingFailureConfigurationError("Maximum attempts must be a positive integer.")

    return normalized_code, normalized_message


def calculate_processing_retry_delay(
    *,
    attempt_count: int,
    initial_delay_seconds: int,
    backoff_multiplier: float,
    max_delay_seconds: int,
    jitter_ratio: float,
    random_sample: float,
) -> float:
    """Calculate capped exponential backoff from an explicit random sample."""

    integer_settings = {
        "attempt_count": attempt_count,
        "initial_delay_seconds": initial_delay_seconds,
        "max_delay_seconds": max_delay_seconds,
    }
    for name, value in integer_settings.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ProcessingFailureConfigurationError(f"{name} must be a positive integer.")

    if max_delay_seconds < initial_delay_seconds:
        raise ProcessingFailureConfigurationError(
            "Maximum retry delay must be greater than or equal to the initial delay."
        )

    if (
        not isinstance(backoff_multiplier, (int, float))
        or isinstance(backoff_multiplier, bool)
        or not math.isfinite(backoff_multiplier)
        or backoff_multiplier < 1
    ):
        raise ProcessingFailureConfigurationError(
            "Retry backoff multiplier must be a finite number greater than or equal to one."
        )

    if (
        not isinstance(jitter_ratio, (int, float))
        or isinstance(jitter_ratio, bool)
        or not math.isfinite(jitter_ratio)
        or not 0 <= jitter_ratio <= 1
    ):
        raise ProcessingFailureConfigurationError(
            "Retry jitter ratio must be a finite number between zero and one."
        )

    if (
        not isinstance(random_sample, (int, float))
        or isinstance(random_sample, bool)
        or not math.isfinite(random_sample)
        or not 0 <= random_sample <= 1
    ):
        raise ProcessingFailureConfigurationError("Random sample must be between zero and one.")

    try:
        base_delay = min(
            initial_delay_seconds * backoff_multiplier ** (attempt_count - 1),
            max_delay_seconds,
        )
    except OverflowError:
        base_delay = float(max_delay_seconds)

    jitter_factor = 1 + jitter_ratio * (2 * random_sample - 1)
    return min(base_delay * jitter_factor, float(max_delay_seconds))


async def transition_processing_failure(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    disposition: ProcessingFailureDisposition,
    error_code: str,
    error_message: str,
    settings: Settings | None = None,
) -> ProcessingFailureResult:
    """Persist a classified processing failure using a fenced transaction.

    Modernization failures lock project, run, then operation, matching cancellation and
    completion. Callers should provide a concise safe diagnostic, not exception reprs or
    document text.
    """

    if session.in_transaction():
        raise ProcessingFailureTransactionError(
            "Processing failure service requires ownership of the session transaction."
        )

    try:
        operation_type = ProcessingOperationType(claim.operation_type)
    except (TypeError, ValueError):
        raise ProcessingFailureLeaseLostError(
            "Processing lease is expired or no longer owned by this worker."
        ) from None

    effective_settings = settings or get_settings()
    normalized_code, normalized_message = _validate_failure_input(
        disposition=disposition,
        error_code=error_code,
        error_message=error_message,
        max_attempts=effective_settings.processing_worker_max_attempts,
    )

    retry_delay: float | None = None
    if disposition == ProcessingFailureDisposition.RETRYABLE:
        if claim.attempt_count >= effective_settings.processing_worker_max_attempts:
            target_status = ProcessingOperationStatus.NEEDS_ATTENTION
        else:
            target_status = ProcessingOperationStatus.RETRY_WAIT
            retry_delay = calculate_processing_retry_delay(
                attempt_count=claim.attempt_count,
                initial_delay_seconds=effective_settings.processing_retry_initial_delay_seconds,
                backoff_multiplier=effective_settings.processing_retry_backoff_multiplier,
                max_delay_seconds=effective_settings.processing_retry_max_delay_seconds,
                jitter_ratio=effective_settings.processing_retry_jitter_ratio,
                random_sample=random.random(),
            )
    elif disposition == ProcessingFailureDisposition.PERMANENT:
        target_status = ProcessingOperationStatus.FAILED
    else:
        target_status = ProcessingOperationStatus.NEEDS_ATTENTION

    values = {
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

    async with session.begin():
        modernization_run: ModernizationRun | None = None
        reconstruction_job: ReconstructionJob | None = None
        if operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS:
            if (
                claim.project_id is None
                or claim.reconstruction_job_id is None
                or claim.modernization_run_id is None
            ):
                raise ProcessingFailureLeaseLostError(
                    "Processing lease is expired or no longer owned by this worker."
                )

            project = await session.scalar(
                select(Project).where(Project.id == claim.project_id).with_for_update()
            )
            modernization_run = await session.scalar(
                select(ModernizationRun)
                .where(
                    ModernizationRun.id == claim.modernization_run_id,
                    ModernizationRun.parent_project_id == claim.project_id,
                    ModernizationRun.reconstruction_job_id == claim.reconstruction_job_id,
                    ModernizationRun.status == ModernizationRunStatus.RUNNING,
                    ModernizationRun.attempt_count == claim.attempt_count,
                )
                .with_for_update()
            )
            if project is None or modernization_run is None:
                raise ProcessingFailureLeaseLostError(
                    "The modernization run is no longer current for this worker attempt."
                )
        elif operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS:
            if claim.project_id is None or claim.reconstruction_job_id is None:
                raise ProcessingFailureLeaseLostError(
                    "Processing lease is expired or no longer owned by this worker."
                )
            project = await session.scalar(
                select(Project).where(Project.id == claim.project_id).with_for_update()
            )
            reconstruction_job = await session.scalar(
                select(ReconstructionJob)
                .join(
                    ReconstructionProject,
                    ReconstructionJob.reconstruction_project_id == ReconstructionProject.id,
                )
                .where(
                    ReconstructionJob.id == claim.reconstruction_job_id,
                    ReconstructionProject.project_id == claim.project_id,
                    ReconstructionJob.status.in_(
                        {ReconstructionJobStatus.QUEUED, ReconstructionJobStatus.RUNNING}
                    ),
                )
                .with_for_update()
            )
            if project is None or reconstruction_job is None:
                raise ProcessingFailureLeaseLostError(
                    "The reconstruction job is no longer current for this worker attempt."
                )

        statement = (
            update(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id == claim.file_asset_id,
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == claim.reconstruction_job_id,
                ProcessingOperation.modernization_run_id == claim.modernization_run_id,
                ProcessingOperation.operation_type == operation_type,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .values(**values)
            .returning(
                ProcessingOperation.status,
                ProcessingOperation.next_attempt_at,
            )
        )
        transitioned = (await session.execute(statement)).one_or_none()

        if transitioned is None:
            raise ProcessingFailureLeaseLostError(
                "Processing lease is expired or no longer owned by this worker."
            )

        if operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS:
            if modernization_run is None:
                raise ProcessingFailureLeaseLostError(
                    "The modernization run is no longer current for this worker attempt."
                )
            modernization_run.last_error_code = normalized_code
            modernization_run.last_error = normalized_message[:500]
            if transitioned.status != ProcessingOperationStatus.RETRY_WAIT:
                modernization_run.status = ModernizationRunStatus.FAILED
                modernization_run.outcome = ModernizationOutcome.FAILURE
        elif (
            operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS
            and reconstruction_job is not None
            and transitioned.status != ProcessingOperationStatus.RETRY_WAIT
        ):
            active_checkpoints = list(
                (
                    await session.scalars(
                        select(ReconstructionStageCheckpoint)
                        .where(
                            ReconstructionStageCheckpoint.reconstruction_job_id
                            == reconstruction_job.id,
                            ReconstructionStageCheckpoint.status
                            == ReconstructionCheckpointStatus.RUNNING,
                        )
                        .with_for_update()
                    )
                ).all()
            )
            for checkpoint in active_checkpoints:
                now = datetime.now(UTC)
                checkpoint.status = ReconstructionCheckpointStatus.FAILED
                checkpoint.finished_at = now
                checkpoint.last_error_code = normalized_code
                checkpoint.last_error = normalized_message
                session.add(
                    ReconstructionStageAttempt(
                        reconstruction_job_id=reconstruction_job.id,
                        stage=checkpoint.stage,
                        attempt_number=checkpoint.attempt_count,
                        error_code=normalized_code,
                        error=normalized_message,
                        failed_at=now,
                    )
                )
            reconstruction_job.status = ReconstructionJobStatus.FAILED
            reconstruction_job.outcome = ReconstructionOutcome.FAILURE
            reconstruction_job.current_stage = None
            await close_reconstruction_processing_operations(
                session,
                reconstruction_job.id,
                error_code="RECONSTRUCTION_JOB_FAILED",
                error="Reconstruction analysis failed permanently or exhausted its attempts.",
            )

        result = ProcessingFailureResult(
            status=transitioned.status,
            next_attempt_at=transitioned.next_attempt_at,
        )

    logger.info(
        "Processing operation failure transition persisted",
        extra={
            "event": (
                "processing_retry_scheduled"
                if result.status == ProcessingOperationStatus.RETRY_WAIT
                else "processing_operation_transitioned"
            ),
            "operation_id": claim.operation_id,
            "worker_id": claim.lease_owner,
            "outcome": result.status.value,
            "error_code": normalized_code,
            "next_attempt_at": result.next_attempt_at,
            "retry_delay_seconds": retry_delay,
        },
    )
    return result
