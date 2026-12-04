"""Claim and execute durable processing operations."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionResult,
    ProcessingOperationExecutor,
)


class ProcessingOperationExecutionError(RuntimeError):
    """Safe wrapper for unexpected errors while executing a claimed operation."""

    def __init__(self, operation_id: UUID) -> None:
        super().__init__("Processing operation execution failed.")
        self.operation_id = operation_id


class ProcessingOperationWorker:
    """Claim and process at most one durable processing operation per iteration."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        worker_id: str,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._worker_id = worker_id
        self._executor = ProcessingOperationExecutor(session_factory, settings)

    async def run_once(self) -> ProcessingExecutionResult | None:
        """Claim one eligible operation and pass it to the fenced executor."""

        async with self._session_factory() as session:
            claim: ProcessingClaim | None = await claim_next_processing_operation(
                session,
                worker_id=self._worker_id,
                lease_seconds=self._settings.processing_worker_lease_seconds,
                settings=self._settings,
            )

        if claim is None:
            return None

        try:
            return await self._executor.process_claim(claim)
        except Exception:
            raise ProcessingOperationExecutionError(claim.operation_id) from None
