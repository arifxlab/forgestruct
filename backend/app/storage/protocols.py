from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol

from backend.app.staging.protocols import DurableStagingBackend
from backend.app.storage.types import StoredObjectMetadata


class StorageBackend(Protocol):
    """Contract for persistent file storage implementations.

    Implementations must publish objects atomically.
    """

    async def store(self, source: Path, storage_key: str) -> None:
        """Atomically persist a staged file under the provided storage key."""
        ...

    async def store_with_intent(
        self,
        source: Path,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]],
        after_write: Callable[[], Awaitable[None]],
    ) -> StoredObjectMetadata:
        """Publish or verify an object under its OS gate and durable intent."""
        ...

    async def store_from_staging(
        self,
        staging: DurableStagingBackend,
        staging_key: str,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]],
        after_write: Callable[[], Awaitable[None]],
    ) -> StoredObjectMetadata:
        """Consume staging and publish storage while holding both object gates."""
        ...

    async def inspect_with_intent(
        self,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]],
        after_write: Callable[[], Awaitable[None]],
    ) -> StoredObjectMetadata | None:
        """Inspect an existing object and reconcile its intent under the gate."""
        ...

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        """Copy a stored object to a new local destination without overwriting it."""
        ...

    async def inspect(self, storage_key: str) -> StoredObjectMetadata:
        """Calculate actual size and SHA-256 from a stored object."""
        ...

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""
        ...

    async def delete_with_intent(
        self,
        storage_key: str,
        *,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        """Close its durable intent and delete under the same object gate."""
        ...

    async def delete_temporary_with_intent(
        self,
        temporary_key: str,
        *,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        """Delete a recognized storage temporary under its inventory gate."""
        ...

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""
        ...
