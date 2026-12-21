from datetime import datetime, timedelta

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.services.processing_claim import ProcessingClaim


class ProcessingLeaseConfigurationError(ValueError):
    """Raised when processing lease configuration is invalid."""


class ProcessingLeaseTransactionError(RuntimeError):
    """Raised when the lease service does not own the transaction."""


class ProcessingLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns a processing lease."""


async def renew_processing_lease(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    lease_seconds: int,
) -> datetime:
    """Extend a processing lease while the worker still owns it."""

    if session.in_transaction():
        raise ProcessingLeaseTransactionError(
            "Processing lease service requires ownership of the session transaction."
        )

    if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool):
        raise ProcessingLeaseConfigurationError("Lease duration must be an integer.")

    if lease_seconds <= 0:
        raise ProcessingLeaseConfigurationError("Lease duration must be greater than zero.")

    try:
        operation_type = ProcessingOperationType(claim.operation_type)
    except (TypeError, ValueError):
        raise ProcessingLeaseLostError(
            "Processing lease is expired or no longer owned by this worker."
        ) from None

    async with session.begin():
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
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .values(lease_expires_at=func.clock_timestamp() + timedelta(seconds=lease_seconds))
            .returning(ProcessingOperation.lease_expires_at)
        )
        renewed_until = await session.scalar(statement)
        if renewed_until is None:
            raise ProcessingLeaseLostError(
                "Processing lease is expired or no longer owned by this worker."
            )
        return renewed_until
