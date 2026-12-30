import hashlib
import os
import stat
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TypeVar
from uuid import UUID

from backend.app.core.disk_capacity import require_free_space
from backend.app.core.logging import get_logger
from backend.app.filesystem_gates import (
    FileSystemGate,
    acquire_filesystem_gates,
    hold_filesystem_gate,
    run_blocking_to_completion,
)
from backend.app.staging.exceptions import (
    InvalidStagingChunkError,
    InvalidStagingKeyError,
    StagingBackendError,
    StagingObjectAlreadyExistsError,
    StagingObjectNotFoundError,
    StagingUploadTooLargeError,
)
from backend.app.staging.types import StagedObject, StagingObjectMetadata

logger = get_logger(__name__)

_T = TypeVar("_T")


class LocalDurableStaging:
    """Durable local filesystem implementation of the staging protocol."""

    def __init__(self, root: str | Path, *, min_free_bytes: int = 0) -> None:
        self._min_free_bytes = min_free_bytes
        self._root = Path(root).expanduser().resolve()
        self._incoming = self._root / "incoming"
        self._ready = self._root / "ready"

    @staticmethod
    def _validate_staging_key(staging_key: str) -> str:
        """Accept only canonical UUID strings as staging keys."""

        try:
            parsed_key = UUID(staging_key)
        except (ValueError, TypeError, AttributeError) as exc:
            raise InvalidStagingKeyError("Staging key must be a valid UUID.") from exc

        canonical_key = str(parsed_key)

        if staging_key != canonical_key:
            raise InvalidStagingKeyError("Staging key must use canonical UUID format.")

        return canonical_key

    def _validate_directories_sync(
        self,
        *,
        create: bool,
        require_incoming: bool = True,
        require_ready: bool = True,
    ) -> bool:
        """Validate required staging directories without following symlinks.

        Return False when a required directory is absent and creation was not
        requested. Existing paths that are not real directories are rejected.
        """

        try:
            if create:
                self._root.mkdir(parents=True, exist_ok=True)

            root_stat = self._root.lstat()
            if not stat.S_ISDIR(root_stat.st_mode):
                raise StagingBackendError("Staging root must be a real directory.")

            if create:
                self._incoming.mkdir(exist_ok=True)
                self._ready.mkdir(exist_ok=True)

            incoming_stat = self._incoming.lstat() if require_incoming else None
            ready_stat = self._ready.lstat() if require_ready else None
        except FileNotFoundError as exc:
            if not create:
                return False
            raise StagingBackendError("Unable to initialize staging directories.") from exc
        except StagingBackendError:
            raise
        except OSError as exc:
            message = (
                "Unable to initialize staging directories."
                if create
                else "Unable to inspect staging directories."
            )
            raise StagingBackendError(message) from exc

        if incoming_stat is not None and not stat.S_ISDIR(incoming_stat.st_mode):
            raise StagingBackendError("Incoming staging path must be a real directory.")
        if ready_stat is not None and not stat.S_ISDIR(ready_stat.st_mode):
            raise StagingBackendError("Ready staging path must be a real directory.")
        if (
            incoming_stat is not None
            and ready_stat is not None
            and incoming_stat.st_dev != ready_stat.st_dev
        ):
            raise StagingBackendError("Incoming and ready directories must share a filesystem.")

        return True

    def _ensure_directories_sync(self) -> None:
        """Create and validate the staging directory hierarchy."""

        self._validate_directories_sync(create=True)

    def _get_incoming_path(self, staging_key: str) -> Path:
        canonical_key = self._validate_staging_key(staging_key)
        return self._incoming / f"{canonical_key}.part"

    def _get_ready_path(self, staging_key: str) -> Path:
        canonical_key = self._validate_staging_key(staging_key)
        return self._ready / canonical_key

    def gate_for_key(self, staging_key: str) -> FileSystemGate:
        canonical_key = self._validate_staging_key(staging_key)
        return FileSystemGate(self._root, "local-staging-object", canonical_key)

    def _create_incoming_sync(self, staging_key: str) -> tuple[int, Path]:
        """Create an incoming file without overwriting an existing path."""

        self._ensure_directories_sync()
        incoming_path = self._get_incoming_path(staging_key)

        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        flags |= getattr(os, "O_BINARY", 0)

        try:
            require_free_space(self._root, needed_bytes=0, reserve_bytes=self._min_free_bytes)
            descriptor = os.open(incoming_path, flags, 0o600)
        except FileExistsError as exc:
            raise StagingObjectAlreadyExistsError(
                "An incoming staging file already exists for this key."
            ) from exc
        except OSError as exc:
            raise StagingBackendError("Unable to create incoming staging file.") from exc

        return descriptor, incoming_path

    @staticmethod
    def _write_sync(descriptor: int, chunk: bytes) -> None:
        """Write an entire chunk, handling partial operating-system writes."""

        view = memoryview(chunk)

        while view:
            written = os.write(descriptor, view)

            if written <= 0:
                raise OSError("Filesystem write made no progress.")

            view = view[written:]

    @staticmethod
    def _sync_and_close_sync(descriptor: int) -> None:
        """Synchronize file contents and always close the descriptor."""

        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _close_sync(descriptor: int) -> None:
        os.close(descriptor)

    def _publish_sync(self, incoming_path: Path, staging_key: str) -> Path:
        """Atomically expose a complete file without replacing an existing one."""

        if not self._validate_directories_sync(create=False):
            raise StagingBackendError("Staging directories disappeared before publication.")

        ready_path = self._get_ready_path(staging_key)

        try:
            os.link(incoming_path, ready_path)

        except FileExistsError as exc:
            raise StagingObjectAlreadyExistsError(
                "A ready staging object already exists for this key."
            ) from exc

        except OSError as exc:
            raise StagingBackendError("Unable to publish the ready staging object.") from exc

        try:
            incoming_path.unlink()
        except OSError as exc:
            logger.warning(
                "Unable to remove incoming staging file after publication",
                extra={
                    "event": "staging_file_publication_cleanup_failed",
                    "staging_key": staging_key,
                    "incoming_path": str(incoming_path),
                },
                exc_info=(
                    type(exc),
                    exc,
                    exc.__traceback__,
                ),
            )
            raise StagingBackendError(
                "Unable to remove the incoming staging link after publication."
            ) from exc

        return ready_path

    def _cleanup_incoming_sync(self, incoming_path: Path, staging_key: str) -> None:
        """Best-effort cleanup without following symbolic links."""

        if not self._validate_directories_sync(
            create=False,
            require_ready=False,
        ):
            return

        try:
            file_stat = incoming_path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning(
                "Unable to inspect incomplete staging file during cleanup",
                extra={"event": "staging_file_inspection_failed", "staging_key": staging_key},
                exc_info=(
                    type(exc),
                    exc,
                    exc.__traceback__,
                ),
            )
            return

        if not stat.S_ISREG(file_stat.st_mode):
            logger.error(
                "Refusing to remove a non-regular incoming staging path",
                extra={"event": "staging_file_removal_failed", "staging_key": staging_key},
            )
            return

        try:
            incoming_path.unlink()
        except OSError as exc:
            logger.warning(
                "Unable to remove incomplete staging file",
                extra={"event": "staging_file_removal_failed", "staging_key": staging_key},
                exc_info=(
                    type(exc),
                    exc,
                    exc.__traceback__,
                ),
            )

    def _inspect_sync(self, staging_key: str) -> StagingObjectMetadata:
        """Read a ready object and calculate its actual content metadata."""

        if not self._validate_directories_sync(
            create=False,
            require_incoming=False,
        ):
            raise StagingObjectNotFoundError("Ready staging object does not exist.")

        ready_path = self._get_ready_path(staging_key)

        try:
            object_stat = ready_path.lstat()
        except FileNotFoundError as exc:
            raise StagingObjectNotFoundError("Ready staging object does not exist.") from exc
        except OSError as exc:
            raise StagingBackendError("Unable to inspect ready staging object.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StagingBackendError("Ready staging object must be a regular file.")

        digest = hashlib.sha256()
        size_bytes = 0

        try:
            with ready_path.open("rb") as staged_file:
                while chunk := staged_file.read(1024 * 1024):
                    digest.update(chunk)
                    size_bytes += len(chunk)

        except OSError as exc:
            raise StagingBackendError("Unable to read ready staging object.") from exc

        return StagingObjectMetadata(
            staging_key=staging_key,
            size_bytes=size_bytes,
            sha256=digest.hexdigest(),
        )

    def _incoming_size_sync(self, staging_key: str) -> int | None:
        if not self._validate_directories_sync(create=False, require_ready=False):
            return None
        try:
            object_stat = self._get_incoming_path(staging_key).lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StagingBackendError("Unable to inspect incoming staging file.") from exc
        if not stat.S_ISREG(object_stat.st_mode):
            raise StagingBackendError("Incoming staging file must be a regular file.")
        return object_stat.st_size

    def _get_ready_path_sync(self, staging_key: str) -> Path:
        """Return the path of an existing regular ready object."""

        if not self._validate_directories_sync(
            create=False,
            require_incoming=False,
        ):
            raise StagingObjectNotFoundError("Ready staging object does not exist.")

        ready_path = self._get_ready_path(staging_key)

        try:
            object_stat = ready_path.lstat()
        except FileNotFoundError as exc:
            raise StagingObjectNotFoundError("Ready staging object does not exist.") from exc
        except OSError as exc:
            raise StagingBackendError("Unable to inspect ready staging object.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StagingBackendError("Ready staging object must be a regular file.")

        return ready_path

    def _delete_sync(
        self,
        path: Path,
        description: str,
        require_incoming: bool,
        require_ready: bool,
    ) -> None:
        """Delete a regular file idempotently without following symlinks."""

        if not self._validate_directories_sync(
            create=False,
            require_incoming=require_incoming,
            require_ready=require_ready,
        ):
            return

        try:
            object_stat = path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StagingBackendError(f"Unable to inspect {description}.") from exc

        if not stat.S_ISREG(object_stat.st_mode):
            raise StagingBackendError(f"{description.capitalize()} must be a regular file.")

        try:
            path.unlink()
        except FileNotFoundError:
            # Another cleanup worker may have deleted the file after lstat().
            return
        except PermissionError as exc:
            try:
                path.lstat()
            except FileNotFoundError:
                # Windows can report access denied when another worker unlinks it.
                return
            except OSError:
                pass
            raise StagingBackendError(f"Unable to delete {description}.") from exc
        except OSError as exc:
            raise StagingBackendError(f"Unable to delete {description}.") from exc

    @staticmethod
    def _run_gated_sync(
        gate: FileSystemGate,
        function: Callable[..., _T],
        *args: object,
    ) -> _T:
        with acquire_filesystem_gates((gate,)):
            return function(*args)

    async def stage(
        self,
        chunks: AsyncIterable[bytes],
        staging_key: str,
        max_size_bytes: int,
        after_publish: Callable[[StagedObject], Awaitable[None]] | None = None,
    ) -> StagedObject:
        """Stream, synchronize, and atomically publish a ready staging object."""

        canonical_key = self._validate_staging_key(staging_key)
        async with hold_filesystem_gate(self.gate_for_key(canonical_key)):
            staged_object = await self._stage_under_gate(chunks, canonical_key, max_size_bytes)
            if after_publish is not None:
                await after_publish(staged_object)
            return staged_object

    async def _stage_under_gate(
        self,
        chunks: AsyncIterable[bytes],
        canonical_key: str,
        max_size_bytes: int,
    ) -> StagedObject:

        if max_size_bytes <= 0:
            raise ValueError("Maximum staging size must be positive.")

        descriptor, incoming_path = await run_blocking_to_completion(
            self._create_incoming_sync,
            canonical_key,
        )

        digest = hashlib.sha256()
        size_bytes = 0
        published = False

        try:
            async for chunk in chunks:
                if not isinstance(chunk, bytes):
                    raise InvalidStagingChunkError("Staging stream must yield bytes.")

                if size_bytes + len(chunk) > max_size_bytes:
                    raise StagingUploadTooLargeError(
                        "Upload exceeds the configured staging size limit."
                    )

                if chunk:
                    await run_blocking_to_completion(
                        self._write_sync,
                        descriptor,
                        chunk,
                    )
                    digest.update(chunk)
                    size_bytes += len(chunk)

            try:
                await run_blocking_to_completion(
                    self._sync_and_close_sync,
                    descriptor,
                )
            finally:
                descriptor = -1

            await run_blocking_to_completion(
                self._publish_sync,
                incoming_path,
                canonical_key,
            )
            published = True

            return StagedObject(
                staging_key=canonical_key,
                size_bytes=size_bytes,
                sha256=digest.hexdigest(),
            )

        finally:
            if descriptor >= 0:
                try:
                    await run_blocking_to_completion(
                        self._close_sync,
                        descriptor,
                    )
                except OSError:
                    logger.exception(
                        "Unable to close incoming staging file",
                        extra={"staging_key": canonical_key},
                    )

            if not published:
                try:
                    await run_blocking_to_completion(
                        self._cleanup_incoming_sync,
                        incoming_path,
                        canonical_key,
                    )
                except Exception:
                    logger.exception(
                        "Unexpected failure while cleaning incoming staging file",
                        extra={"staging_key": canonical_key},
                    )

    async def inspect(self, staging_key: str) -> StagingObjectMetadata:
        """Verify a ready object's actual size and SHA-256 digest."""

        canonical_key = self._validate_staging_key(staging_key)
        return await run_blocking_to_completion(
            self._run_gated_sync,
            self.gate_for_key(canonical_key),
            self._inspect_sync,
            canonical_key,
        )

    async def inspect_with_intent(
        self,
        staging_key: str,
        after_inspect: Callable[[StagingObjectMetadata], Awaitable[None]],
        after_missing: Callable[[], Awaitable[None]] | None = None,
    ) -> StagingObjectMetadata:
        """Inspect and reconcile the ready intent without releasing its gate."""

        canonical_key = self._validate_staging_key(staging_key)
        async with hold_filesystem_gate(self.gate_for_key(canonical_key)):
            try:
                metadata = await run_blocking_to_completion(self._inspect_sync, canonical_key)
            except StagingObjectNotFoundError:
                if after_missing is not None:
                    await after_missing()
                raise
            await after_inspect(metadata)
            return metadata

    async def incoming_size(self, staging_key: str) -> int | None:
        """Measure the incoming file, or return None if there is none.

        The caller must hold the staging gate, so call this only from an intent callback.
        """

        canonical_key = self._validate_staging_key(staging_key)
        return await run_blocking_to_completion(self._incoming_size_sync, canonical_key)

    @asynccontextmanager
    async def consume_ready(self, staging_key: str) -> AsyncIterator[Path]:
        """Yield the ready path while preventing concurrent staging cleanup."""

        canonical_key = self._validate_staging_key(staging_key)
        async with hold_filesystem_gate(self.gate_for_key(canonical_key)):
            ready_path = await run_blocking_to_completion(
                self._get_ready_path_sync,
                canonical_key,
            )
            yield ready_path

    async def delete_ready(self, staging_key: str) -> None:
        """Delete a ready object idempotently."""

        canonical_key = self._validate_staging_key(staging_key)
        ready_path = self._get_ready_path(canonical_key)

        await run_blocking_to_completion(
            self._run_gated_sync,
            self.gate_for_key(canonical_key),
            self._delete_sync,
            ready_path,
            "ready staging object",
            False,
            True,
        )

    async def delete_ready_with_intent(
        self,
        staging_key: str,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        canonical_key = self._validate_staging_key(staging_key)
        async with hold_filesystem_gate(self.gate_for_key(canonical_key)):
            if not await before_delete():
                return False
            await run_blocking_to_completion(
                self._delete_sync,
                self._get_ready_path(canonical_key),
                "ready staging object",
                False,
                True,
            )
            await after_delete()
            return True

    async def delete_incoming(self, staging_key: str) -> None:
        """Delete an incomplete incoming upload idempotently."""

        canonical_key = self._validate_staging_key(staging_key)
        incoming_path = self._get_incoming_path(canonical_key)

        await run_blocking_to_completion(
            self._run_gated_sync,
            self.gate_for_key(canonical_key),
            self._delete_sync,
            incoming_path,
            "incoming staging file",
            True,
            False,
        )

    async def delete_incoming_with_intent(
        self,
        staging_key: str,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        canonical_key = self._validate_staging_key(staging_key)
        async with hold_filesystem_gate(self.gate_for_key(canonical_key)):
            if not await before_delete():
                return False
            await run_blocking_to_completion(
                self._delete_sync,
                self._get_incoming_path(canonical_key),
                "incoming staging file",
                True,
                False,
            )
            await after_delete()
            return True
