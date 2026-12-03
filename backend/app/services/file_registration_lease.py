from datetime import datetime, timedelta

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import FileRegistrationStatus
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.services.registration_claim import RegistrationClaim


class RegistrationLeaseConfigurationError(ValueError):
    """Raised when lease renewal configuration is invalid."""


class RegistrationLeaseTransactionError(RuntimeError):
    """Raised when the lease service does not own the session transaction."""


class RegistrationLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns a registration lease."""


async def renew_registration_lease(
    session: AsyncSession,
    claim: RegistrationClaim,
    *,
    lease_seconds: int,
) -> datetime:
    """Extend a registration lease while the worker still owns it."""

    if session.in_transaction():
        raise RegistrationLeaseTransactionError(
            "Registration lease service requires ownership of the session transaction."
        )

    if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool):
        raise RegistrationLeaseConfigurationError("Lease duration must be an integer.")

    if lease_seconds <= 0:
        raise RegistrationLeaseConfigurationError("Lease duration must be greater than zero.")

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
            .values(lease_expires_at=func.clock_timestamp() + timedelta(seconds=lease_seconds))
            .returning(FileRegistrationOperation.lease_expires_at)
        )

        renewed_until = await session.scalar(statement)

        if renewed_until is None:
            raise RegistrationLeaseLostError(
                "Registration lease is expired or no longer owned by this worker."
            )

        return renewed_until
