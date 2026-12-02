from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RegistrationClaim:
    """Immutable snapshot of a worker's registration lease."""

    operation_id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None

    staging_key: str
    original_filename: str
    original_extension: str | None
    declared_media_type: str | None

    size_bytes: int
    sha256: str

    storage_backend: str
    storage_key: str

    attempt_count: int
    lease_generation: int
    lease_owner: str
    lease_expires_at: datetime
