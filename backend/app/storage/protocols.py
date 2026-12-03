from pathlib import Path
from typing import Protocol

from backend.app.storage.types import StoredObjectMetadata


class StorageBackend(Protocol):
    """Contract for persistent file storage implementations.

    Implementations must publish objects atomically.
    """

    async def store(self, source: Path, storage_key: str) -> None:
        """Atomically persist a staged file under the provided storage key."""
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

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""
        ...
