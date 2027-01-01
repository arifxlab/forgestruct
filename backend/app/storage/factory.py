from backend.app.core.config import Settings
from backend.app.storage.local import LocalStorageBackend
from backend.app.storage.protocols import StorageBackend


class UnsupportedStorageBackendError(RuntimeError):
    """Raised when a requested storage backend has no implementation."""


def create_storage_backend_for(
    storage_backend: str,
    settings: Settings,
) -> StorageBackend:
    """Construct a storage backend for a specific stored-object backend name."""

    if storage_backend == "local":
        return LocalStorageBackend(
            root=settings.storage_local_path,
            min_free_bytes=settings.storage_min_free_bytes,
            temporary_min_free_bytes=settings.temporary_min_free_bytes,
        )

    raise UnsupportedStorageBackendError(f"Storage backend '{storage_backend}' is not implemented.")


def create_storage_backend(settings: Settings) -> StorageBackend:
    """Construct the configured storage backend."""

    return create_storage_backend_for(settings.storage_backend, settings)
