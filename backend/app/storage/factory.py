from backend.app.core.config import Settings
from backend.app.storage.local import LocalStorageBackend
from backend.app.storage.protocols import StorageBackend


class UnsupportedStorageBackendError(RuntimeError):
    """Raised when a configured storage backend has no implementation."""


def create_storage_backend(settings: Settings) -> StorageBackend:
    """Construct the configured storage backend."""

    if settings.storage_backend == "local":
        return LocalStorageBackend(root=settings.storage_local_path)

    raise UnsupportedStorageBackendError(
        f"Storage backend '{settings.storage_backend}' is not implemented."
    )
