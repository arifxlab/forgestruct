from unittest.mock import Mock

import pytest
from backend.app.services.file_registration_claim import (
    RegistrationClaimConfigurationError,
    RegistrationClaimTransactionError,
    claim_next_registration,
)
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def inactive_session() -> Mock:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = False
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "worker_id",
    [
        "",
        "   ",
        "x" * 151,
    ],
)
async def test_rejects_invalid_worker_id(
    inactive_session: Mock,
    worker_id: str,
) -> None:
    with pytest.raises(RegistrationClaimConfigurationError):
        await claim_next_registration(
            inactive_session,
            worker_id=worker_id,
            lease_seconds=120,
            max_attempts=8,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("lease_seconds", [0, -1])
async def test_rejects_non_positive_lease_duration(
    inactive_session: Mock,
    lease_seconds: int,
) -> None:
    with pytest.raises(RegistrationClaimConfigurationError):
        await claim_next_registration(
            inactive_session,
            worker_id="worker-test",
            lease_seconds=lease_seconds,
            max_attempts=8,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("max_attempts", [0, -1])
async def test_rejects_non_positive_max_attempts(
    inactive_session: Mock,
    max_attempts: int,
) -> None:
    with pytest.raises(RegistrationClaimConfigurationError):
        await claim_next_registration(
            inactive_session,
            worker_id="worker-test",
            lease_seconds=120,
            max_attempts=max_attempts,
        )


@pytest.mark.asyncio
async def test_rejects_session_with_existing_transaction() -> None:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = True

    with pytest.raises(RegistrationClaimTransactionError):
        await claim_next_registration(
            session,
            worker_id="worker-test",
            lease_seconds=120,
            max_attempts=8,
        )
