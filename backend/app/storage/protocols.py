from pathlib import Path
from typing import Protocol


class StorageBackend(Protocol):
    """Contract for persistent file storage implementations.

    Implementations must publish objects atomically.

    A successful store() call makes the complete object available under
    storage_key. A failed call must not publish a new object or modify an
    existing object at that key.

    Temporary artifacts may remain if cleanup fails, but they must never
    be exposed as storage objects.
    """

    async def store(self, source: Path, storage_key: str) -> None:
        """Atomically persist a staged file under a platform-generated key.

        On success, the complete object must be available at storage_key.
        On failure, no new object may be published and any pre-existing
        object at that key must remain untouched.
        """

        ...

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""

        ...

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""

        ...
