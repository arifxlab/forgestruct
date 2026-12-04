from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.services import processing_operation_worker as worker_module
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingExecutionResult,
)
from backend.app.services.processing_operation_worker import (
    ProcessingOperationExecutionError,
    ProcessingOperationWorker,
)


class SessionContext(AbstractAsyncContextManager[AsyncMock]):
    def __init__(self) -> None:
        self.session = AsyncMock()
        self.closed = False

    async def __aenter__(self) -> AsyncMock:
        return self.session

    async def __aexit__(self, exc_type, exc_value, traceback) -> bool:
        self.closed = True
        return False


def build_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
    )


def build_claim() -> ProcessingClaim:
    return ProcessingClaim(
        operation_id=uuid4(),
        file_asset_id=uuid4(),
        operation_type="pdf_extraction",
        attempt_count=1,
        lease_generation=1,
        lease_owner="processing-worker-test",
        lease_expires_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_worker_claims_once_and_executes_after_claim_session_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = build_settings()
    claim = build_claim()
    result = ProcessingExecutionResult(
        operation_id=claim.operation_id,
        outcome=ProcessingExecutionOutcome.COMPLETED,
    )
    session_context = SessionContext()
    session_factory = Mock(return_value=session_context)
    claim_operation = AsyncMock(return_value=claim)
    executor = Mock()

    async def execute_claim(received_claim: ProcessingClaim) -> ProcessingExecutionResult:
        assert session_context.closed
        assert received_claim is claim
        return result

    executor.process_claim = AsyncMock(side_effect=execute_claim)
    monkeypatch.setattr(worker_module, "claim_next_processing_operation", claim_operation)
    monkeypatch.setattr(
        worker_module,
        "ProcessingOperationExecutor",
        Mock(return_value=executor),
    )

    worker = ProcessingOperationWorker(session_factory, settings, "worker-unique")

    actual_result = await worker.run_once()

    assert actual_result is result
    claim_operation.assert_awaited_once_with(
        session_context.session,
        worker_id="worker-unique",
        lease_seconds=settings.processing_worker_lease_seconds,
        settings=settings,
    )
    executor.process_claim.assert_awaited_once_with(claim)


@pytest.mark.asyncio
async def test_worker_returns_none_when_no_operation_is_claimed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_context = SessionContext()
    claim_operation = AsyncMock(return_value=None)
    executor = Mock()
    monkeypatch.setattr(worker_module, "claim_next_processing_operation", claim_operation)
    monkeypatch.setattr(
        worker_module,
        "ProcessingOperationExecutor",
        Mock(return_value=executor),
    )

    worker = ProcessingOperationWorker(
        Mock(return_value=session_context),
        build_settings(),
        "worker",
    )

    assert await worker.run_once() is None
    executor.process_claim.assert_not_called()


@pytest.mark.asyncio
async def test_worker_wraps_unexpected_execution_error_without_leaking_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_claim()
    session_context = SessionContext()
    executor = Mock()
    executor.process_claim = AsyncMock(side_effect=RuntimeError("private document text"))
    monkeypatch.setattr(
        worker_module,
        "claim_next_processing_operation",
        AsyncMock(return_value=claim),
    )
    monkeypatch.setattr(
        worker_module,
        "ProcessingOperationExecutor",
        Mock(return_value=executor),
    )

    worker = ProcessingOperationWorker(
        Mock(return_value=session_context),
        build_settings(),
        "worker",
    )

    with pytest.raises(ProcessingOperationExecutionError) as error:
        await worker.run_once()

    assert error.value.operation_id == claim.operation_id
    assert "private document text" not in str(error.value)
