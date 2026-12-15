from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import cast
from uuid import uuid4

import pytest
from backend.app.models.enums import ProcessingOperationType
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_lease import (
    ProcessingLeaseLostError,
    renew_processing_lease,
)
from sqlalchemy.ext.asyncio import AsyncSession


class TransactionContext:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None


class SessionStub:
    def __init__(self) -> None:
        self.renewed_until = datetime.now(UTC) + timedelta(minutes=10)
        self.statements: list[object] = []

    def in_transaction(self) -> bool:
        return False

    def begin(self) -> TransactionContext:
        return TransactionContext()

    async def scalar(self, statement: object) -> datetime | None:
        self.statements.append(statement)
        return self.renewed_until


def build_claim(operation_type: str) -> ProcessingClaim:
    return ProcessingClaim(
        operation_id=uuid4(),
        file_asset_id=uuid4(),
        operation_type=operation_type,
        attempt_count=1,
        lease_generation=1,
        lease_owner="processing-worker",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation_type", list(ProcessingOperationType))
async def test_supported_operation_types_can_renew_a_lease(
    operation_type: ProcessingOperationType,
) -> None:
    session = SessionStub()

    renewed_until = await renew_processing_lease(
        cast(AsyncSession, session),
        build_claim(operation_type.value),
        lease_seconds=600,
    )

    assert renewed_until == session.renewed_until
    assert len(session.statements) == 1


@pytest.mark.asyncio
async def test_unsupported_operation_type_is_rejected_before_updating() -> None:
    session = SessionStub()

    with pytest.raises(ProcessingLeaseLostError):
        await renew_processing_lease(
            cast(AsyncSession, session),
            build_claim("unsupported_operation"),
            lease_seconds=600,
        )

    assert session.statements == []
