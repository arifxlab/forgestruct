import hashlib
import os
import shutil
import stat
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import TypeVar
from uuid import UUID

from backend.app.core.disk_capacity import require_free_space
from backend.app.core.logging import get_logger
from backend.app.filesystem_gates import (
    FileSystemGate,
    acquire_filesystem_gates,
    hold_filesystem_gate,
    hold_filesystem_gates,
    run_blocking_to_completion,
)
from backend.app.storage.types import StoredObjectMetadata

logger = get_logger(__name__)
_T = TypeVar("_T")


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

    def __init__(
        self,
        root: str | Path,
        *,
        min_free_bytes: int = 0,
        temporary_min_free_bytes: int = 0,
    ) -> None:
        self._min_free_bytes = min_free_bytes
        self._temporary_min_free_bytes = temporary_min_free_bytes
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

    def gate_for_key(self, storage_key: str) -> FileSystemGate:
        canonical_key = self._validate_storage_key(storage_key)
        return FileSystemGate(self._root, "local-storage-object", canonical_key)

    def gate_for_destination(self, destination: str | Path) -> FileSystemGate:
        canonical_destination = os.path.normcase(
            os.path.normpath(str(Path(destination).expanduser().resolve()))
        )
        return FileSystemGate(
            self._root,
            "local-storage-copy-destination",
            canonical_destination,
        )

    def _copy_temporary_path(self, destination: Path) -> Path:
        canonical_destination = os.path.normcase(
            os.path.normpath(str(Path(destination).expanduser().resolve()))
        )
        temporary_name = hashlib.sha256(canonical_destination.encode("utf-8")).hexdigest()
        return Path(destination).parent / f".forgestruct-copy-{temporary_name}.tmp"

    @staticmethod
    def gate_for_temporary_source(source: str | Path) -> FileSystemGate | None:
        canonical_source = Path(source).expanduser().resolve()
        if not (
            canonical_source.name.startswith("forgestruct-") and canonical_source.suffix == ".stage"
        ):
            return None
        return FileSystemGate(
            canonical_source.parent,
            "local-upload-temporary-source",
            str(canonical_source),
        )

    def gate_for_copy_temporary(self, temporary_path: str | Path) -> FileSystemGate:
        return FileSystemGate(
            self._root,
            "local-storage-copy-temporary",
            Path(temporary_path).name,
        )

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
        temporary_path = self._root / f".upload-{storage_key}.tmp"

        self._ensure_root()
        self._validate_source(source)

        try:
            try:
                try:
                    temporary_stat = temporary_path.lstat()
                except FileNotFoundError:
                    temporary_stat = None
                if temporary_stat is not None:
                    if not stat.S_ISREG(temporary_stat.st_mode):
                        raise StorageBackendError("Temporary storage path is not a regular file.")
                    temporary_path.unlink()
                # Publishing an object that is already stored needs no space.
                if not destination.exists():
                    require_free_space(
                        self._root,
                        needed_bytes=source.stat().st_size,
                        reserve_bytes=self._min_free_bytes,
                    )
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
                descriptor = os.open(temporary_path, flags, 0o600)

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
                temporary_path = self._copy_temporary_path(destination)
                temporary_path.unlink(missing_ok=True)
                require_free_space(
                    destination.parent,
                    needed_bytes=opened_object_stat.st_size,
                    reserve_bytes=self._temporary_min_free_bytes,
                )
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
                temporary_descriptor = os.open(temporary_path, flags, 0o600)
            except OSError as exc:
                raise StorageBackendError("Unable to create a temporary destination file.") from exc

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
        """Delete the final object and deterministic write temp without following links."""

        destination = self._get_object_path(storage_key)
        self._ensure_root()
        temporary_path = self._root / f".upload-{storage_key}.tmp"

        for path in (destination, temporary_path):
            try:
                object_stat = path.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise StorageBackendError("Unable to inspect stored object.") from exc

            if not stat.S_ISREG(object_stat.st_mode):
                raise StorageBackendError("Stored object is not a regular file.")

            try:
                path.unlink()
            except FileNotFoundError:
                continue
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

    def _delete_temporary_sync(self, temporary_key: str) -> None:
        if Path(temporary_key).name != temporary_key or not temporary_key.endswith(".tmp"):
            raise StorageBackendError("Storage temporary key is invalid.")
        self._ensure_root()
        temporary_path = self._root / temporary_key
        try:
            temporary_stat = temporary_path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageBackendError("Unable to inspect storage temporary file.") from exc
        if not stat.S_ISREG(temporary_stat.st_mode):
            raise StorageBackendError("Storage temporary path is not a regular file.")
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StorageBackendError("Unable to delete storage temporary file.") from exc

    def _store_with_gates_sync(
        self,
        source: Path,
        storage_key: str,
    ) -> None:
        gates = [self.gate_for_key(storage_key)]
        source_gate = self.gate_for_temporary_source(source)
        if source_gate is not None:
            gates.append(source_gate)
        with acquire_filesystem_gates(gates):
            self._store_sync(source, storage_key)

    def _copy_with_gates_sync(self, storage_key: str, destination: Path) -> None:
        temporary_path = self._copy_temporary_path(destination)
        with acquire_filesystem_gates(
            (
                self.gate_for_key(storage_key),
                self.gate_for_destination(destination),
                self.gate_for_copy_temporary(temporary_path),
            )
        ):
            self._copy_to_sync(storage_key, destination)

    def _run_key_operation_sync(self, storage_key: str, operation: Callable[..., _T]) -> _T:
        with acquire_filesystem_gates((self.gate_for_key(storage_key),)):
            return operation(storage_key)

    async def store(self, source: Path, storage_key: str) -> None:
        """Persist a staged file under a platform-generated key."""

        await run_blocking_to_completion(self._store_with_gates_sync, source, storage_key)

    async def store_from_staging(
        self,
        staging: object,
        staging_key: str,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]] | None = None,
        after_write: Callable[[], Awaitable[None]] | None = None,
    ) -> StoredObjectMetadata:
        """Consume a ready staging object while holding both object gates."""

        gate_for_key = getattr(staging, "gate_for_key", None)
        ready_path_sync = getattr(staging, "_get_ready_path_sync", None)
        if not callable(gate_for_key) or not callable(ready_path_sync):
            raise TypeError("Staging backend does not support coordinated local consumption.")

        async with hold_filesystem_gates(
            (self.gate_for_key(storage_key), gate_for_key(staging_key))
        ):
            source = await run_blocking_to_completion(ready_path_sync, staging_key)
            if before_write is not None:
                await before_write()
            with suppress(StorageObjectAlreadyExistsError):
                await run_blocking_to_completion(self._store_sync, source, storage_key)
            metadata = await run_blocking_to_completion(self._inspect_sync, storage_key)
            if after_write is not None:
                await after_write()
            return metadata

    async def inspect_with_intent(
        self,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]],
        after_write: Callable[[], Awaitable[None]],
    ) -> StoredObjectMetadata | None:
        """Inspect an existing object and validate its intent under the object gate."""

        async with hold_filesystem_gates((self.gate_for_key(storage_key),)):
            try:
                metadata = await run_blocking_to_completion(self._inspect_sync, storage_key)
            except StorageObjectNotFoundError:
                return None
            await before_write()
            await after_write()
            return metadata

    async def store_with_intent(
        self,
        source: Path,
        storage_key: str,
        *,
        before_write: Callable[[], Awaitable[None]],
        after_write: Callable[[], Awaitable[None]],
    ) -> StoredObjectMetadata:
        """Validate and record a durable intent while its object gate is held."""

        gates = [self.gate_for_key(storage_key)]
        source_gate = self.gate_for_temporary_source(source)
        if source_gate is not None:
            gates.append(source_gate)
        async with hold_filesystem_gates(gates):
            await before_write()
            with suppress(StorageObjectAlreadyExistsError):
                await run_blocking_to_completion(self._store_sync, source, storage_key)
            metadata = await run_blocking_to_completion(self._inspect_sync, storage_key)
            await after_write()
            return metadata

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        """Copy a stored object to a local destination without overwriting it."""

        await run_blocking_to_completion(self._copy_with_gates_sync, storage_key, destination)

    async def inspect(self, storage_key: str) -> StoredObjectMetadata:
        """Verify actual stored-object content metadata."""

        return await run_blocking_to_completion(
            self._run_key_operation_sync,
            storage_key,
            self._inspect_sync,
        )

    async def delete(self, storage_key: str) -> None:
        """Delete a stored object by its storage key."""

        await run_blocking_to_completion(
            self._run_key_operation_sync,
            storage_key,
            self._delete_sync,
        )

    async def delete_with_intent(
        self,
        storage_key: str,
        *,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        async with hold_filesystem_gate(self.gate_for_key(storage_key)):
            if not await before_delete():
                return False
            await run_blocking_to_completion(self._delete_sync, storage_key)
            await after_delete()
            return True

    async def delete_temporary_with_intent(
        self,
        temporary_key: str,
        *,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        if Path(temporary_key).name != temporary_key or not temporary_key.endswith(".tmp"):
            raise StorageBackendError("Storage temporary key is invalid.")
        if temporary_key.startswith(".upload-"):
            object_key = temporary_key[len(".upload-") : -len(".tmp")]
            try:
                normalized_key = str(UUID(object_key))
            except ValueError:
                normalized_key = ""
            gate = (
                self.gate_for_key(normalized_key)
                if normalized_key == object_key
                else FileSystemGate(self._root, "local-storage-legacy-temporary", temporary_key)
            )
        elif temporary_key.startswith(".forgestruct-copy-"):
            gate = self.gate_for_copy_temporary(self._root / temporary_key)
        else:
            gate = FileSystemGate(self._root, "local-storage-legacy-temporary", temporary_key)

        async with hold_filesystem_gate(gate):
            if not await before_delete():
                return False
            await run_blocking_to_completion(self._delete_temporary_sync, temporary_key)
            await after_delete()
            return True

    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""

        return await run_blocking_to_completion(
            self._run_key_operation_sync,
            storage_key,
            self._exists_sync,
        )
