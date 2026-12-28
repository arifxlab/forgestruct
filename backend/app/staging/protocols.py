from collections.abc import AsyncIterable, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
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
        after_publish: Callable[[StagedObject], Awaitable[None]] | None = None,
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
        - Await after_publish before releasing the staging gate, so that a cleanup waiting for
          the gate cannot act on the finished object before its publication is recorded.
        """

        ...

    async def inspect(self, staging_key: str) -> StagingObjectMetadata:
        """Calculate actual size and SHA-256 from a ready object's content."""

        ...

    async def inspect_with_intent(
        self,
        staging_key: str,
        after_inspect: Callable[[StagingObjectMetadata], Awaitable[None]],
        after_missing: Callable[[], Awaitable[None]] | None = None,
    ) -> StagingObjectMetadata:
        """Inspect a ready object and reconcile its intent under the staging gate."""

        ...

    async def incoming_size(self, staging_key: str) -> int | None:
        """Measure the incoming file, or return None if there is none.

        Call this only from an intent callback, which already holds the staging gate.
        """

        ...

    def consume_ready(self, staging_key: str) -> AbstractAsyncContextManager[Path]:
        """Keep the ready-object gate held for the complete scoped read."""

        ...

    async def delete_ready(self, staging_key: str) -> None:
        """Delete a ready object idempotently.

        Concurrent deletion attempts must not fail merely because another
        caller has already removed the object.
        """

        ...

    async def delete_ready_with_intent(
        self,
        staging_key: str,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        """Close the ready intent and delete while retaining its staging gate."""
        ...

    async def delete_incoming(self, staging_key: str) -> None:
        """Delete an incomplete incoming upload idempotently.

        Staging implementations must coordinate cleanup with active uploads and
        staging admission using their cross-process object gate.
        """

        ...

    async def delete_incoming_with_intent(
        self,
        staging_key: str,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        """Close the incoming intent and delete while retaining its staging gate."""
        ...
