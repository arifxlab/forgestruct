from pathlib import Path
from typing import Protocol


class StorageBackend(Protocol):
    """Contract for persistent file storage implementations."""

    async def store(self, source: Path, storage_key: str) -> None:
        """Persist a staged file under a platform-generated storage key."""
        ...

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""
        ...

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""
        ...
