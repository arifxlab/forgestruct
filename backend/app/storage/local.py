import asyncio
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path
from uuid import UUID

from backend.app.core.logging import get_logger
from backend.app.storage.types import StoredObjectMetadata

logger = get_logger(__name__)


class StorageError(Exception):
    """Base exception for storage-related failures."""


class InvalidStorageKeyError(StorageError):
    """Raised when a storage key is not a canonical UUID."""


class StorageBackendError(StorageError):
    """Raised when a storage operation cannot be completed."""


class StorageObjectAlreadyExistsError(StorageError):
    """Raised when a storage key is already occupied."""


class StorageObjectNotFoundError(StorageError):
    """Raised when a required storage object does not exist."""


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
        """Create and validate the configured storage root."""

        try:
            self._root.mkdir(parents=True, exist_ok=True)
            root_stat = self._root.lstat()
        except OSError as exc:
            raise StorageBackendError(
                "Unable to create or inspect the configured storage root."
            ) from exc

        if not stat.S_ISDIR(root_stat.st_mode):
            raise StorageBackendError(
                "Configured storage root must be a real directory, not a symlink."
            )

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

                # Hard-link creation atomically publishes the complete object
                # and fails if the destination already exists.
                os.link(temporary_path, destination)

            except FileExistsError as exc:
                raise StorageObjectAlreadyExistsError(
                    "A storage object already exists for this key."
                ) from exc

            except OSError as exc:
                raise StorageBackendError("Unable to persist the staged file.") from exc

        finally:
            if temporary_path is not None:
                cleanup_error: Exception | None = None

                for _ in range(2):
                    try:
                        temporary_path.unlink(missing_ok=True)
                        cleanup_error = None
                        break
                    except Exception as exc:
                        cleanup_error = exc

                if cleanup_error is not None:
                    logger.warning(
                        "Unable to clean up temporary storage file",
                        extra={
                            "event": "storage_temporary_file_cleanup_failed",
                            "storage_key": storage_key,
                            "temporary_path": str(temporary_path),
                        },
                        exc_info=(
                            type(cleanup_error),
                            cleanup_error,
                            cleanup_error.__traceback__,
                        ),
                    )

    def _copy_to_sync(self, storage_key: str, destination: Path) -> None:
        """Copy a stored object without following symlinks or overwriting files."""

        source = self._get_object_path(storage_key)
        destination = Path(destination)
        temporary_path: Path | None = None
        source_descriptor: int | None = None
        temporary_descriptor: int | None = None

        self._ensure_root()

        try:
            try:
                object_stat = source.lstat()
            except FileNotFoundError as exc:
                raise StorageObjectNotFoundError(
                    "The requested storage object does not exist."
                ) from exc
            except OSError as exc:
                raise StorageBackendError("Unable to inspect stored object.") from exc

            if not stat.S_ISREG(object_stat.st_mode):
                raise StorageBackendError("Stored object is not a regular file.")

            try:
                destination_directory_stat = destination.parent.stat()
            except OSError as exc:
                raise StorageBackendError("Unable to inspect destination directory.") from exc

            if not stat.S_ISDIR(destination_directory_stat.st_mode):
                raise StorageBackendError("Destination directory must be an existing directory.")

            try:
                source_descriptor = os.open(
                    source,
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                )
                opened_object_stat = os.fstat(source_descriptor)
            except FileNotFoundError as exc:
                raise StorageObjectNotFoundError(
                    "The requested storage object does not exist."
                ) from exc
            except OSError as exc:
                raise StorageBackendError("Unable to read stored object.") from exc

            if not stat.S_ISREG(opened_object_stat.st_mode):
                raise StorageBackendError("Stored object is not a regular file.")

            try:
                temporary_descriptor, temporary_name = tempfile.mkstemp(
                    prefix=".forgestruct-copy-",
                    suffix=".tmp",
                    dir=destination.parent,
                )
            except OSError as exc:
                raise StorageBackendError("Unable to create a temporary destination file.") from exc

            temporary_path = Path(temporary_name)

            source_file = os.fdopen(source_descriptor, "rb")
            source_descriptor = None
            with source_file:
                temporary_file = os.fdopen(temporary_descriptor, "wb")
                temporary_descriptor = None
                with temporary_file:
                    shutil.copyfileobj(source_file, temporary_file)
                    temporary_file.flush()
                    os.fsync(temporary_file.fileno())

            try:
                os.link(temporary_path, destination)
            except FileExistsError as exc:
                raise StorageBackendError("Destination file already exists.") from exc
            except OSError as exc:
                raise StorageBackendError("Unable to publish copied file.") from exc

        finally:
            for descriptor in (source_descriptor, temporary_descriptor):
                if descriptor is not None:
                    try:
                        os.close(descriptor)
                    except OSError:
                        logger.warning(
                            "Unable to close a file descriptor for copied storage object",
                            extra={
                                "event": "storage_descriptor_close_failed",
                                "storage_key": storage_key,
                            },
                            exc_info=True,
                        )

            if temporary_path is not None:
                cleanup_error: Exception | None = None

                for _ in range(2):
                    try:
                        temporary_path.unlink(missing_ok=True)
                        cleanup_error = None
                        break
                    except Exception as exc:
                        cleanup_error = exc

                if cleanup_error is not None:
                    logger.warning(
                        "Unable to clean up temporary copy file",
                        extra={
                            "storage_key": storage_key,
                            "temporary_path": str(temporary_path),
                        },
                        exc_info=(
                            type(cleanup_error),
                            cleanup_error,
                            cleanup_error.__traceback__,
                        ),
                    )

    def _inspect_sync(self, storage_key: str) -> StoredObjectMetadata:
        """Calculate actual size and SHA-256 without following symlinks."""

        destination = self._get_object_path(storage_key)
        self._ensure_root()

        try:
            object_stat = destination.lstat()
        except FileNotFoundError as exc:
            raise StorageObjectNotFoundError(
                "The requested storage object does not exist."
            ) from exc
        except OSError as exc:
            raise StorageBackendError("Unable to inspect stored object.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StorageBackendError("Stored object is not a regular file.")

        digest = hashlib.sha256()
        actual_size = 0

        try:
            with destination.open("rb") as stored_file:
                while chunk := stored_file.read(1024 * 1024):
                    actual_size += len(chunk)
                    digest.update(chunk)
        except OSError as exc:
            raise StorageBackendError("Unable to read stored object.") from exc

        return StoredObjectMetadata(
            storage_key=storage_key,
            size_bytes=actual_size,
            sha256=digest.hexdigest(),
        )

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
        """Persist a staged file under a platform-generated key."""

        await asyncio.to_thread(self._store_sync, source, storage_key)

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        """Copy a stored object to a local destination without overwriting it."""

        await asyncio.to_thread(self._copy_to_sync, storage_key, destination)

    async def inspect(self, storage_key: str) -> StoredObjectMetadata:
        """Verify actual stored-object content metadata."""

        return await asyncio.to_thread(self._inspect_sync, storage_key)

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""

        await asyncio.to_thread(self._delete_sync, storage_key)

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""

        return await asyncio.to_thread(self._exists_sync, storage_key)
