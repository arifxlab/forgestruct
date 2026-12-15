from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.logging import get_logger
from backend.app.models.enums import FileRegistrationStatus
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.services.registration_claim import RegistrationClaim

logger = get_logger(__name__)


class RegistrationClaimConfigurationError(ValueError):
    """Raised when worker claim configuration is invalid."""


class RegistrationClaimTransactionError(RuntimeError):
    """Raised when the claim service does not own the session transaction."""


def _mark_needs_attention(
    operation: FileRegistrationOperation,
    *,
    error_code: str,
    error_message: str,
    expired_processing_lease: bool,
) -> None:
    operation.status = FileRegistrationStatus.NEEDS_ATTENTION
    if expired_processing_lease:
        operation.lease_generation += 1
    operation.lease_owner = None
    operation.lease_expires_at = None
    operation.next_attempt_at = None
    operation.last_error_code = operation.last_error_code or error_code
    operation.last_error = operation.last_error or error_message


async def claim_next_registration(
    session: AsyncSession,
    *,
    worker_id: str,
    lease_seconds: int,
    max_attempts: int,
) -> RegistrationClaim | None:
    """Atomically claim one eligible registration operation."""

    if session.in_transaction():
        raise RegistrationClaimTransactionError(
            "Registration claim service requires ownership of the session transaction."
        )

    if not isinstance(worker_id, str) or not worker_id.strip():
        raise RegistrationClaimConfigurationError("Worker ID must be a non-empty string.")

    worker_id = worker_id.strip()

    if len(worker_id) > 150:
        raise RegistrationClaimConfigurationError("Worker ID must not exceed 150 characters.")

    if lease_seconds <= 0:
        raise RegistrationClaimConfigurationError("Lease duration must be greater than zero.")

    if max_attempts <= 0:
        raise RegistrationClaimConfigurationError("Maximum attempts must be greater than zero.")

    eligible_operation = or_(
        FileRegistrationOperation.status == FileRegistrationStatus.PENDING,
        (FileRegistrationOperation.status == FileRegistrationStatus.RETRY_WAIT)
        & (FileRegistrationOperation.next_attempt_at <= func.clock_timestamp()),
        (FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING)
        & (FileRegistrationOperation.lease_expires_at <= func.clock_timestamp()),
    )

    async with session.begin():
        while True:
            operation = await session.scalar(
                select(FileRegistrationOperation)
                .where(eligible_operation)
                .order_by(
                    FileRegistrationOperation.created_at,
                    FileRegistrationOperation.id,
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )

            if operation is None:
                return None

            database_now = await session.scalar(select(func.clock_timestamp()))
            if database_now is None:
                raise RuntimeError("PostgreSQL did not return the current timestamp.")

            expired_processing_lease = operation.status == FileRegistrationStatus.PROCESSING
            if expired_processing_lease:
                operation.recovery_count += 1
                operation.last_recovered_at = database_now
                operation.last_attempt_finished_at = database_now

            if operation.attempt_count >= max_attempts:
                _mark_needs_attention(
                    operation,
                    error_code="REGISTRATION_ATTEMPTS_EXHAUSTED",
                    error_message=(
                        "The file registration operation exhausted its configured attempt limit."
                    ),
                    expired_processing_lease=expired_processing_lease,
                )
                logger.warning(
                    "Registration operation exhausted its attempts",
                    extra={
                        "event": "registration_attempts_exhausted",
                        "operation_id": operation.id,
                        "worker_id": worker_id,
                        "outcome": FileRegistrationStatus.NEEDS_ATTENTION.value,
                        "error_code": "REGISTRATION_ATTEMPTS_EXHAUSTED",
                        "lease_generation": operation.lease_generation,
                        "recovered_expired_lease": expired_processing_lease,
                    },
                )
                await session.flush()
                continue

            staging_key = operation.staging_key
            original_filename = operation.original_filename
            sha256 = operation.sha256
            storage_backend = operation.storage_backend
            storage_key = operation.storage_key
            if (
                staging_key is None
                or original_filename is None
                or sha256 is None
                or storage_backend is None
                or storage_key is None
            ):
                _mark_needs_attention(
                    operation,
                    error_code="REGISTRATION_OPERATION_DATA_INVALID",
                    error_message=(
                        "The file registration operation is missing required persisted metadata."
                    ),
                    expired_processing_lease=expired_processing_lease,
                )
                logger.error(
                    "Registration operation has incomplete persisted metadata",
                    extra={
                        "event": "registration_operation_data_invalid",
                        "operation_id": operation.id,
                        "worker_id": worker_id,
                        "outcome": FileRegistrationStatus.NEEDS_ATTENTION.value,
                        "error_code": "REGISTRATION_OPERATION_DATA_INVALID",
                        "lease_generation": operation.lease_generation,
                    },
                )
                await session.flush()
                continue

            operation.status = FileRegistrationStatus.PROCESSING
            operation.attempt_count += 1
            operation.lease_generation += 1
            operation.lease_owner = worker_id
            operation.lease_expires_at = database_now + timedelta(seconds=lease_seconds)
            operation.next_attempt_at = None
            operation.last_attempt_started_at = database_now
            operation.last_attempt_finished_at = None

            await session.flush()

            if expired_processing_lease:
                logger.warning(
                    "Registration operation reclaimed after its lease expired",
                    extra={
                        "event": "registration_operation_lease_recovered",
                        "operation_id": operation.id,
                        "worker_id": worker_id,
                        "lease_generation": operation.lease_generation,
                        "recovery_count": operation.recovery_count,
                        "outcome": "reclaimed",
                    },
                )

            return RegistrationClaim(
                operation_id=operation.id,
                project_id=operation.project_id,
                ingestion_batch_id=operation.ingestion_batch_id,
                staging_key=staging_key,
                original_filename=original_filename,
                original_extension=operation.original_extension,
                declared_media_type=operation.declared_media_type,
                size_bytes=operation.size_bytes,
                sha256=sha256,
                storage_backend=storage_backend,
                storage_key=storage_key,
                attempt_count=operation.attempt_count,
                lease_generation=operation.lease_generation,
                lease_owner=operation.lease_owner,
                lease_expires_at=operation.lease_expires_at,
            )
