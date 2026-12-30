from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.services.processing_operations_admin import (
    OperationNotEligibleError,
    recover_processing_operation,
    retry_failed_processing_operation,
)
from sqlalchemy.ext.asyncio import AsyncSession


def make_operation(
    *,
    status: ProcessingOperationStatus = ProcessingOperationStatus.PROCESSING,
    attempt_count: int = 1,
    lease_expires_at: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        file_asset_id=uuid4(),
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=status,
        attempt_count=attempt_count,
        lease_generation=3,
        lease_owner="worker-old",
        lease_expires_at=lease_expires_at,
        next_attempt_at=None,
        last_attempt_finished_at=None,
        last_error_code=None,
        last_error=None,
        recovery_count=0,
        last_recovered_at=None,
    )


def make_session(*scalar_results: object) -> AsyncMock:
    session = AsyncMock(spec=AsyncSession)
    session.in_transaction.return_value = False
    session.scalar.side_effect = scalar_results
    session.begin = MagicMock(return_value=AsyncMock())
    return session


def deterministic_settings(*, max_attempts: int = 3):
    return get_settings().model_copy(
        update={
            "processing_worker_max_attempts": max_attempts,
            "processing_retry_initial_delay_seconds": 10,
            "processing_retry_backoff_multiplier": 2.0,
            "processing_retry_max_delay_seconds": 120,
            "processing_retry_jitter_ratio": 0.0,
        }
    )


@pytest.mark.asyncio
async def test_recovery_fences_an_expired_lease_and_schedules_backoff() -> None:
    now = datetime.now(UTC)
    operation = make_operation(lease_expires_at=now - timedelta(minutes=1))
    session = make_session(operation, now, FileAssetStatus.AVAILABLE)

    result = await recover_processing_operation(
        session,
        operation.id,
        actor_user_id=uuid4(),
        reason="checked by an operator",
        settings=deterministic_settings(),
    )

    assert result.status == ProcessingOperationStatus.RETRY_WAIT
    assert result.lease_generation == 4
    assert result.next_attempt_at == now + timedelta(seconds=10)
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.recovery_count == 1
    assert operation.last_recovered_at == now
    session.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_recovery_preserves_attention_state_at_attempt_limit() -> None:
    now = datetime.now(UTC)
    operation = make_operation(
        attempt_count=3,
        lease_expires_at=now - timedelta(seconds=1),
    )
    session = make_session(operation, now, FileAssetStatus.AVAILABLE)

    result = await recover_processing_operation(
        session,
        operation.id,
        actor_user_id=uuid4(),
        reason="checked by an operator",
        settings=deterministic_settings(max_attempts=3),
    )

    assert result.status == ProcessingOperationStatus.NEEDS_ATTENTION
    assert result.next_attempt_at is None
    assert operation.last_error_code == "PROCESSING_ATTEMPTS_EXHAUSTED"
    assert operation.recovery_count == 1


@pytest.mark.asyncio
async def test_recovery_rejects_nonexpired_or_ineligible_file_operations() -> None:
    now = datetime.now(UTC)
    operation = make_operation(lease_expires_at=now + timedelta(minutes=1))
    session = make_session(operation, now)

    with pytest.raises(OperationNotEligibleError, match="expired processing lease"):
        await recover_processing_operation(
            session,
            operation.id,
            actor_user_id=uuid4(),
            reason="checked by an operator",
            settings=deterministic_settings(),
        )

    assert operation.lease_generation == 3
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_retry_uses_backoff_and_respects_attempt_limit() -> None:
    now = datetime.now(UTC)
    operation = make_operation(
        status=ProcessingOperationStatus.FAILED,
        lease_expires_at=None,
    )
    operation.attempt_count = 1
    session = make_session(operation, FileAssetStatus.AVAILABLE, now)

    result = await retry_failed_processing_operation(
        session,
        operation.id,
        actor_user_id=uuid4(),
        reason="checked by an operator",
        settings=deterministic_settings(max_attempts=2),
    )

    assert result.status == ProcessingOperationStatus.RETRY_WAIT
    assert result.next_attempt_at == now + timedelta(seconds=10)
    assert operation.lease_generation == 4

    exhausted = make_operation(status=ProcessingOperationStatus.FAILED, attempt_count=2)
    exhausted_session = make_session(exhausted)
    with pytest.raises(OperationNotEligibleError, match="retry limit"):
        await retry_failed_processing_operation(
            exhausted_session,
            exhausted.id,
            actor_user_id=uuid4(),
            reason="checked by an operator",
            settings=deterministic_settings(max_attempts=2),
        )
    exhausted_session.flush.assert_not_awaited()
