from collections.abc import AsyncIterable
from pathlib import Path
from typing import Protocol

from backend.app.staging.types import StagedObject, StagingObjectMetadata


class DurableStagingBackend(Protocol):
    """Contract for durable, recoverable upload staging."""

    async def stage(
        self,
        chunks: AsyncIterable[bytes],
        staging_key: str,
        max_size_bytes: int,
    ) -> StagedObject:
        """Stream and atomically publish a complete staging object.

        Implementations must:
        - Reject invalid staging keys.
        - Enforce the size limit while receiving chunks.
        - Calculate SHA-256 incrementally.
        - Never overwrite an existing staging object.
        - Publish only after the incoming file is fully synchronized.
        - Expose only complete objects after successful publication.
        - Treat published ready objects as immutable.
        - Preserve ready objects if publication cleanup fails.
        """

        ...

    async def inspect(self, staging_key: str) -> StagingObjectMetadata:
        """Calculate actual size and SHA-256 from a ready object's content."""

        ...

    async def get_ready_path(self, staging_key: str) -> Path:
        """Resolve a local path to an existing ready object.

        The returned path is a convenience for local filesystem consumers.
        It is not the durable identity of the staging object.
        """

        ...

    async def delete_ready(self, staging_key: str) -> None:
        """Delete a ready object idempotently.

        Concurrent deletion attempts must not fail merely because another
        caller has already removed the object.
        """

        ...

    async def delete_incoming(self, staging_key: str) -> None:
        """Delete an incomplete incoming upload idempotently.

        Callers must coordinate cleanup with active uploads and staging
        admission. Implementations do not guarantee cross-process lifecycle
        coordination by themselves.
        """

        ...
