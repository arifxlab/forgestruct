import asyncio
import hashlib
import stat
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import (
    DEFAULT_STORAGE_PROJECT_QUOTA_BYTES,
    DEFAULT_STORAGE_TOTAL_QUOTA_BYTES,
)
from backend.app.core.logging import get_logger
from backend.app.filesystem_gates import (
    FileSystemGate,
    hold_filesystem_gate,
    run_blocking_to_completion,
)
from backend.app.models.enums import (
    FileAssetStatus,
    IngestionStatus,
    ProjectStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.file_staging import StagedFile
from backend.app.services.project_storage_quota import ensure_project_storage_capacity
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

    source_path = staged_file.path.expanduser().resolve()
    if source_path.name.startswith("forgestruct-") and source_path.suffix == ".stage":
        gate = FileSystemGate(
            source_path.parent,
            "local-upload-temporary-source",
            str(source_path),
        )
        async with hold_filesystem_gate(gate):
            await run_blocking_to_completion(_verify_staged_file_sync, staged_file)
    else:
        await run_blocking_to_completion(_verify_staged_file_sync, staged_file)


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


async def _compensate_storage_write(
    storage: StorageBackend,
    storage_key: str,
    project_id: UUID,
) -> bool:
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
        return True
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
        return False


async def _update_unassociated_storage_intent(
    session: AsyncSession,
    *,
    storage_backend: str,
    storage_key: str,
    state: StorageWriteIntentState,
) -> None:
    async with session.begin():
        project_id = await session.scalar(
            select(StorageWriteIntent.project_id).where(
                StorageWriteIntent.backend == storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == storage_key,
            )
        )
        if project_id is not None:
            project = await session.scalar(
                select(Project).where(Project.id == project_id).with_for_update()
            )
            if project is None:
                raise ProjectNotFoundError("The project for the storage intent no longer exists.")
            if state != StorageWriteIntentState.PURGED and project.status != ProjectStatus.ACTIVE:
                raise ProjectArchivedError("Files cannot be written to a project being deleted.")
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == storage_key,
            )
            .with_for_update()
        )
        if intent is None:
            raise RuntimeError("Registration storage intent disappeared.")
        if intent.project_id != project_id:
            raise RuntimeError("Registration storage intent ownership changed.")
        if intent.state in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            raise RuntimeError("Registration storage intent is already closed.")
        intent.state = state
        if state == StorageWriteIntentState.WRITING:
            intent.write_started_at = func.clock_timestamp()
        elif state == StorageWriteIntentState.PUBLISHED:
            intent.published_at = func.clock_timestamp()
        elif state == StorageWriteIntentState.PURGED:
            intent.purged_at = func.clock_timestamp()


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
    storage_project_quota_bytes: int = DEFAULT_STORAGE_PROJECT_QUOTA_BYTES,
    storage_total_quota_bytes: int = DEFAULT_STORAGE_TOTAL_QUOTA_BYTES,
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
    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None:
            raise ProjectNotFoundError("The requested project does not exist.")
        if project.status != ProjectStatus.ACTIVE:
            raise ProjectArchivedError("Files cannot be registered in an archived project.")
        await ensure_project_storage_capacity(
            session,
            project_id=project_id,
            additional_bytes=staged_file.size_bytes,
            quota_bytes=storage_project_quota_bytes,
            total_quota_bytes=storage_total_quota_bytes,
        )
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
            if batch.status not in (IngestionStatus.PENDING, IngestionStatus.PROCESSING):
                raise IngestionBatchNotWritableError(
                    "The ingestion batch cannot accept additional files."
                )
        session.add(
            StorageWriteIntent(
                backend=backend,
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=storage_key,
                size_bytes=staged_file.size_bytes,
                project_id=project_id,
                is_orphan_cleanup=True,
            )
        )

    try:

        async def begin_intent_write() -> None:
            await _update_unassociated_storage_intent(
                session,
                storage_backend=backend,
                storage_key=storage_key,
                state=StorageWriteIntentState.WRITING,
            )

        async def mark_intent_published() -> None:
            await _update_unassociated_storage_intent(
                session,
                storage_backend=backend,
                storage_key=storage_key,
                state=StorageWriteIntentState.PUBLISHED,
            )

        stored = await storage.store_with_intent(
            staged_file.path,
            storage_key,
            before_write=begin_intent_write,
            after_write=mark_intent_published,
        )
        if (
            stored.storage_key != storage_key
            or stored.size_bytes != staged_file.size_bytes
            or stored.sha256 != staged_file.sha256
        ):
            raise InvalidFileMetadataError("Published storage metadata does not match the source.")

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

            intent = await session.scalar(
                select(StorageWriteIntent)
                .where(
                    StorageWriteIntent.backend == backend,
                    StorageWriteIntent.object_kind
                    == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    StorageWriteIntent.object_key == storage_key,
                )
                .with_for_update()
            )
            if intent is None or intent.state != StorageWriteIntentState.PUBLISHED:
                raise RuntimeError("Registration storage intent was not published.")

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
            intent.file_asset_id = asset.id
            intent.project_id = None
            intent.is_orphan_cleanup = False

        return asset

    except BaseException:
        cleanup_succeeded = await _compensate_storage_write(
            storage,
            storage_key,
            project_id,
        )
        if cleanup_succeeded:
            try:
                await _update_unassociated_storage_intent(
                    session,
                    storage_backend=backend,
                    storage_key=storage_key,
                    state=StorageWriteIntentState.PURGED,
                )
            except Exception:
                logger.exception(
                    "Unable to close compensated registration storage intent",
                    extra={"event": "registration_storage_intent_cleanup_failed"},
                )
        else:
            try:
                async with session.begin():
                    intent = await session.scalar(
                        select(StorageWriteIntent)
                        .where(
                            StorageWriteIntent.backend == backend,
                            StorageWriteIntent.object_kind
                            == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                            StorageWriteIntent.object_key == storage_key,
                        )
                        .with_for_update()
                    )
                    if intent is not None:
                        intent.is_orphan_cleanup = True
            except Exception:
                logger.exception(
                    "Unable to retain failed registration storage cleanup intent",
                    extra={"event": "registration_storage_intent_cleanup_failed"},
                )

        raise
