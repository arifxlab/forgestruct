import asyncio
import os
import shutil
import stat
import tempfile
from pathlib import Path
from uuid import UUID


class StorageError(Exception):
    """Base exception for storage-related failures."""


class InvalidStorageKeyError(StorageError):
    """Raised when a storage key is not a canonical UUID."""


class StorageBackendError(StorageError):
    """Raised when a storage operation cannot be completed."""


class StorageObjectAlreadyExistsError(StorageError):
    """Raised when a storage key is already occupied."""


class LocalStorageBackend:
    """Asynchronous local filesystem storage implementation."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).expanduser().resolve()

    @staticmethod
    def _validate_storage_key(storage_key: str) -> str:
        """Accept only canonical UUID strings as storage keys."""

        try:
            parsed_key = UUID(storage_key)
        except (ValueError, TypeError, AttributeError) as exc:
            raise InvalidStorageKeyError("Storage key must be a valid UUID.") from exc

        canonical_key = str(parsed_key)

        if storage_key != canonical_key:
            raise InvalidStorageKeyError("Storage key must use canonical UUID format.")

        return canonical_key

    def _ensure_root(self) -> None:
        """Create the configured storage root if it does not exist."""

        self._root.mkdir(parents=True, exist_ok=True)

        if not self._root.is_dir():
            raise StorageBackendError("Configured storage root is not a directory.")

    def _get_object_path(self, storage_key: str) -> Path:
        """Resolve a validated storage key inside the storage root."""

        canonical_key = self._validate_storage_key(storage_key)
        object_path = self._root / canonical_key

        if object_path.parent != self._root:
            raise InvalidStorageKeyError("Storage key resolves outside the storage root.")

        return object_path

    @staticmethod
    def _validate_source(source: Path) -> None:
        """Require a regular, non-symlink staged source file."""

        try:
            source_stat = source.lstat()
        except FileNotFoundError as exc:
            raise StorageBackendError("Staged source file does not exist.") from exc
        except OSError as exc:
            raise StorageBackendError("Unable to inspect staged source file.") from exc

        if not stat.S_ISREG(source_stat.st_mode):
            raise StorageBackendError("Staged source must be a regular file.")

    def _store_sync(self, source: Path, storage_key: str) -> None:
        """Atomically publish a file without overwriting an existing object."""

        source = Path(source)
        destination = self._get_object_path(storage_key)
        temporary_path: Path | None = None

        self._ensure_root()
        self._validate_source(source)

        try:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".upload-",
                suffix=".tmp",
                dir=self._root,
            )
            temporary_path = Path(temporary_name)

            with os.fdopen(descriptor, "wb") as temporary_file:
                with source.open("rb") as source_file:
                    shutil.copyfileobj(source_file, temporary_file)

                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            # Hard-link creation is atomic and fails if the destination exists.
            # The temporary file is in the same directory/filesystem.
            os.link(temporary_path, destination)

        except FileExistsError as exc:
            raise StorageObjectAlreadyExistsError(
                "A storage object already exists for this key."
            ) from exc
        except OSError as exc:
            raise StorageBackendError("Unable to persist the staged file.") from exc
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _delete_sync(self, storage_key: str) -> None:
        """Delete a stored object without following symlinks."""

        destination = self._get_object_path(storage_key)
        self._ensure_root()

        try:
            object_stat = destination.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageBackendError("Unable to inspect stored object.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StorageBackendError("Stored object is not a regular file.")

        try:
            destination.unlink()
        except OSError as exc:
            raise StorageBackendError("Unable to delete stored object.") from exc

    def _exists_sync(self, storage_key: str) -> bool:
        """Check for a regular stored object without following symlinks."""

        destination = self._get_object_path(storage_key)
        self._ensure_root()

        try:
            object_stat = destination.lstat()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise StorageBackendError("Unable to inspect stored object.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StorageBackendError("Stored object is not a regular file.")

        return True

    async def store(self, source: Path, storage_key: str) -> None:
        """Persist a staged file under a platform-generated storage key."""

        await asyncio.to_thread(self._store_sync, source, storage_key)

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""

        await asyncio.to_thread(self._delete_sync, storage_key)

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""

        return await asyncio.to_thread(self._exists_sync, storage_key)
