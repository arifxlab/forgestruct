"""Immutable claim snapshot for durable processing operations."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ProcessingClaim:
    """Snapshot of a processing operation and its worker lease."""

    operation_id: UUID
    file_asset_id: UUID
    operation_type: str
    attempt_count: int
    lease_generation: int
    lease_owner: str
    lease_expires_at: datetime
