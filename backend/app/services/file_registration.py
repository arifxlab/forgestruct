import asyncio
import hashlib
import stat
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileAssetStatus,
    IngestionStatus,
    ProjectStatus,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.services.file_staging import StagedFile
from backend.app.storage.protocols import StorageBackend

logger = get_logger(__name__)


class FileRegistrationError(Exception):
    """Base exception for file registration failures."""


class ProjectNotFoundError(FileRegistrationError):
    """Raised when the requested project does not exist."""


class ProjectArchivedError(FileRegistrationError):
    """Raised when files are registered against an archived project."""


class IngestionBatchNotFoundError(FileRegistrationError):
    """Raised when the batch does not belong to the requested project."""


class IngestionBatchNotWritableError(FileRegistrationError):
    """Raised when the ingestion batch cannot accept additional files."""


class InvalidFileMetadataError(FileRegistrationError):
    """Raised when supplied file metadata violates domain constraints."""


def _verify_staged_file_sync(staged_file: StagedFile) -> None:
    """Verify staged file type, actual size, and SHA-256 digest."""

    try:
        file_stat = staged_file.path.lstat()

        if not stat.S_ISREG(file_stat.st_mode):
            raise InvalidFileMetadataError("Staged source must be a regular file.")

        digest = hashlib.sha256()
        actual_size = 0

        with staged_file.path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                actual_size += len(chunk)
                digest.update(chunk)

    except InvalidFileMetadataError:
        raise
    except OSError as exc:
        raise InvalidFileMetadataError("Staged file cannot be read.") from exc

    if actual_size != staged_file.size_bytes:
        raise InvalidFileMetadataError("Staged file size does not match its metadata.")

    if digest.hexdigest() != staged_file.sha256:
        raise InvalidFileMetadataError("Staged file SHA-256 does not match its metadata.")


async def _verify_staged_file(staged_file: StagedFile) -> None:
    """Verify a staged file without blocking the event loop."""

    verification_task = asyncio.create_task(
        asyncio.to_thread(_verify_staged_file_sync, staged_file)
    )
    cancellation_requested = False

    while not verification_task.done():
        try:
            await asyncio.shield(verification_task)
        except asyncio.CancelledError:
            cancellation_requested = True
        except BaseException:
            break

    verification_task.result()

    if cancellation_requested:
        raise asyncio.CancelledError


def _validate_metadata(
    original_filename: str,
    declared_media_type: str | None,
    storage_backend: str,
) -> tuple[str, str | None, str | None, str]:
    """Validate and normalize metadata before performing storage operations."""
    if not isinstance(original_filename, str):
        raise InvalidFileMetadataError("Original filename must be a string.")
    filename = original_filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not filename or filename in {".", ".."}:
        raise InvalidFileMetadataError("Original filename must be a valid filename.")
    if "\x00" in filename:
        raise InvalidFileMetadataError("Original filename must not contain null bytes.")
    if len(filename) > 255:
        raise InvalidFileMetadataError("Original filename exceeds 255 characters.")
    extension = Path(filename).suffix.lower() or None
    if extension is not None and len(extension) > 32:
        raise InvalidFileMetadataError("File extension exceeds 32 characters.")
    if declared_media_type is not None and not isinstance(declared_media_type, str):
        raise InvalidFileMetadataError("Declared media type must be a string.")
    media_type = (
        declared_media_type.strip() if declared_media_type and declared_media_type.strip() else None
    )
    if media_type is not None and len(media_type) > 150:
        raise InvalidFileMetadataError("Declared media type exceeds 150 characters.")
    if not isinstance(storage_backend, str):
        raise InvalidFileMetadataError("Storage backend must be a string.")
    backend = storage_backend.strip()
    if not backend or len(backend) > 30:
        raise InvalidFileMetadataError("Storage backend must contain 1 to 30 characters.")
    return filename, extension, media_type, backend


async def _store_without_abandoning(
    storage: StorageBackend,
    source: Path,
    storage_key: str,
) -> bool:
    """Wait for storage completion even if the caller is cancelled.

    Returns whether cancellation was requested while storage was running.
    Propagates storage failures after the operation has finished.
    """

    store_task = asyncio.create_task(storage.store(source, storage_key))
    cancellation_requested = False

    while not store_task.done():
        try:
            await asyncio.shield(store_task)
        except asyncio.CancelledError:
            cancellation_requested = True
        except BaseException:
            break

    store_task.result()
    return cancellation_requested


async def _compensate_storage_write(
    storage: StorageBackend,
    storage_key: str,
    project_id: UUID,
) -> None:
    """Attempt storage cleanup without abandoning it on task cancellation."""

    cleanup_task = asyncio.create_task(storage.delete(storage_key))

    while not cleanup_task.done():
        try:
            await asyncio.shield(cleanup_task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break

    try:
        cleanup_task.result()
    except BaseException:
        logger.exception(
            "Failed to compensate for file registration failure",
            extra={
                "event": "registration_storage_compensation_failed",
                "error_code": "registration_storage_compensation_failed",
                "storage_key": storage_key,
                "project_id": str(project_id),
            },
        )


async def register_staged_file(
    session: AsyncSession,
    storage: StorageBackend,
    staged_file: StagedFile,
    *,
    project_id: UUID,
    original_filename: str,
    storage_backend: str,
    ingestion_batch_id: UUID | None = None,
    declared_media_type: str | None = None,
) -> FileAsset:
    """Persist a staged file with compensating storage cleanup.

    The service owns its database transaction. The caller must provide a
    session without an already active transaction.
    """

    if staged_file.size_bytes < 0 or len(staged_file.sha256) != 64:
        raise InvalidFileMetadataError("Staged file metadata is invalid.")

    try:
        int(staged_file.sha256, 16)
    except ValueError as exc:
        raise InvalidFileMetadataError("Staged file SHA-256 digest is invalid.") from exc

    filename, extension, media_type, backend = _validate_metadata(
        original_filename,
        declared_media_type,
        storage_backend,
    )

    await _verify_staged_file(staged_file)

    storage_key = str(uuid4())
    object_stored = False

    try:
        async with session.begin():
            project = await session.scalar(
                select(Project).where(Project.id == project_id).with_for_update()
            )

            if project is None:
                raise ProjectNotFoundError("The requested project does not exist.")

            if project.status != ProjectStatus.ACTIVE:
                raise ProjectArchivedError("Files cannot be registered in an archived project.")

            if ingestion_batch_id is not None:
                batch = await session.scalar(
                    select(IngestionBatch)
                    .where(
                        IngestionBatch.id == ingestion_batch_id,
                        IngestionBatch.project_id == project_id,
                    )
                    .with_for_update()
                )

                if batch is None:
                    raise IngestionBatchNotFoundError(
                        "The ingestion batch does not belong to the requested project."
                    )

                if batch.status not in (
                    IngestionStatus.PENDING,
                    IngestionStatus.PROCESSING,
                ):
                    raise IngestionBatchNotWritableError(
                        "The ingestion batch cannot accept additional files."
                    )

            cancellation_requested = await _store_without_abandoning(
                storage,
                staged_file.path,
                storage_key,
            )
            object_stored = True

            if cancellation_requested:
                raise asyncio.CancelledError

            asset = FileAsset(
                project_id=project_id,
                ingestion_batch_id=ingestion_batch_id,
                original_filename=filename,
                original_extension=extension,
                declared_media_type=media_type,
                size_bytes=staged_file.size_bytes,
                sha256=staged_file.sha256,
                storage_backend=backend,
                storage_key=storage_key,
                status=FileAssetStatus.AVAILABLE,
            )

            session.add(asset)
            await session.flush()

        return asset

    except BaseException:
        if object_stored:
            await _compensate_storage_write(
                storage,
                storage_key,
                project_id,
            )

        raise
