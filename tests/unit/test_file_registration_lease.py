from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest
from backend.app.services.file_registration_lease import (
    RegistrationLeaseConfigurationError,
    RegistrationLeaseTransactionError,
    renew_registration_lease,
)
from backend.app.services.registration_claim import RegistrationClaim
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def inactive_session() -> Mock:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = False
    return session


@pytest.fixture
def registration_claim() -> RegistrationClaim:
    return RegistrationClaim(
        operation_id=uuid4(),
        project_id=uuid4(),
        ingestion_batch_id=None,
        staging_key=str(uuid4()),
        original_filename="lease-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        attempt_count=1,
        lease_generation=1,
        lease_owner="worker-test",
        lease_expires_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lease_seconds",
    [0, -1],
)
async def test_rejects_non_positive_lease_duration(
    inactive_session: Mock,
    registration_claim: RegistrationClaim,
    lease_seconds: int,
) -> None:
    with pytest.raises(RegistrationLeaseConfigurationError):
        await renew_registration_lease(
            inactive_session,
            registration_claim,
            lease_seconds=lease_seconds,
        )


@pytest.mark.asyncio
async def test_rejects_boolean_lease_duration(
    inactive_session: Mock,
    registration_claim: RegistrationClaim,
) -> None:
    with pytest.raises(RegistrationLeaseConfigurationError):
        await renew_registration_lease(
            inactive_session,
            registration_claim,
            lease_seconds=True,
        )


@pytest.mark.asyncio
async def test_rejects_non_integer_lease_duration(
    inactive_session: Mock,
    registration_claim: RegistrationClaim,
) -> None:
    with pytest.raises(RegistrationLeaseConfigurationError):
        await renew_registration_lease(
            inactive_session,
            registration_claim,
            lease_seconds=30.5,
        )


@pytest.mark.asyncio
async def test_rejects_session_with_existing_transaction(
    registration_claim: RegistrationClaim,
) -> None:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = True

    with pytest.raises(RegistrationLeaseTransactionError):
        await renew_registration_lease(
            session,
            registration_claim,
            lease_seconds=120,
        )
