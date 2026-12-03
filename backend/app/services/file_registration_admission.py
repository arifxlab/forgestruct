from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileRegistrationStatus,
    IngestionStatus,
    ProjectStatus,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.services.file_registration import (
    FileRegistrationError,
    IngestionBatchNotFoundError,
    IngestionBatchNotWritableError,
    InvalidFileMetadataError,
    ProjectArchivedError,
    ProjectNotFoundError,
    _validate_metadata,
)
from backend.app.services.registration_fingerprint import (
    build_registration_fingerprint,
)
from backend.app.staging.locking import acquire_staging_lock
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.staging.types import StagedObject


class InvalidIdempotencyKeyError(FileRegistrationError):
    """Raised when an idempotency key violates its domain constraints."""


class IdempotencyConflictError(FileRegistrationError):
    """Raised when an idempotency key is reused for different content."""


class StagedObjectMetadataMismatchError(FileRegistrationError):
    """Raised when staged content differs from its supplied metadata."""


class StagingObjectAlreadyClaimedError(FileRegistrationError):
    """Raised when a staging object already belongs to another operation."""


async def admit_file_registration(
    session: AsyncSession,
    staging: DurableStagingBackend,
    *,
    project_id: UUID,
    staged_object: StagedObject,
    idempotency_key: str,
    original_filename: str,
    storage_backend: str,
    ingestion_batch_id: UUID | None = None,
    declared_media_type: str | None = None,
) -> FileRegistrationOperation:
    """Persist a durable registration intent for an already-staged object.

    The service owns its database transaction. The caller must provide a
    session without an already active transaction.

    PostgreSQL is authoritative for operation state. The staging advisory
    lock coordinates admission with future staging-cleanup operations.
    """

    if session.in_transaction():
        raise RuntimeError(
            "File registration admission requires a session without an active transaction."
        )

    if not isinstance(idempotency_key, str):
        raise InvalidIdempotencyKeyError("Idempotency key must be a string.")

    normalized_idempotency_key = idempotency_key.strip()

    if not normalized_idempotency_key or len(normalized_idempotency_key) > 128:
        raise InvalidIdempotencyKeyError("Idempotency key must contain 1 to 128 characters.")

    if not isinstance(project_id, UUID):
        raise InvalidFileMetadataError("Project ID must be a UUID.")

    if ingestion_batch_id is not None and not isinstance(ingestion_batch_id, UUID):
        raise InvalidFileMetadataError("Ingestion batch ID must be a UUID.")

    if not isinstance(staged_object, StagedObject):
        raise InvalidFileMetadataError("Staged object metadata is invalid.")

    if not isinstance(staged_object.staging_key, str) or not staged_object.staging_key.strip():
        raise InvalidFileMetadataError("Staging key must be a non-empty string.")

    if (
        isinstance(staged_object.size_bytes, bool)
        or not isinstance(staged_object.size_bytes, int)
        or staged_object.size_bytes < 0
    ):
        raise InvalidFileMetadataError("Staged object size metadata is invalid.")

    try:
        filename, extension, media_type, backend = _validate_metadata(
            original_filename,
            declared_media_type,
            storage_backend,
        )

        fingerprint = build_registration_fingerprint(
            project_id=project_id,
            ingestion_batch_id=ingestion_batch_id,
            original_filename=filename,
            original_extension=extension,
            declared_media_type=media_type,
            size_bytes=staged_object.size_bytes,
            sha256=staged_object.sha256,
            storage_backend=backend,
        )
    except ValueError as exc:
        raise InvalidFileMetadataError(
            "Staged object or registration metadata is invalid."
        ) from exc

    async with session.begin():
        existing_operation = await session.scalar(
            select(FileRegistrationOperation).where(
                FileRegistrationOperation.project_id == project_id,
                FileRegistrationOperation.idempotency_key == normalized_idempotency_key,
            )
        )

        if existing_operation is not None:
            if existing_operation.request_fingerprint != fingerprint:
                raise IdempotencyConflictError(
                    "The idempotency key was already used for a different request."
                )

            return existing_operation

        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )

        if project is None:
            raise ProjectNotFoundError("The requested project does not exist.")

        # Recheck after obtaining the project lock. Another admission using
        # this project may have committed while this transaction was waiting.
        existing_operation = await session.scalar(
            select(FileRegistrationOperation).where(
                FileRegistrationOperation.project_id == project_id,
                FileRegistrationOperation.idempotency_key == normalized_idempotency_key,
            )
        )

        if existing_operation is not None:
            if existing_operation.request_fingerprint != fingerprint:
                raise IdempotencyConflictError(
                    "The idempotency key was already used for a different request."
                )

            return existing_operation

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

        await acquire_staging_lock(session, staged_object.staging_key)

        existing_staging_operation = await session.scalar(
            select(FileRegistrationOperation).where(
                FileRegistrationOperation.staging_key == staged_object.staging_key
            )
        )

        if existing_staging_operation is not None:
            raise StagingObjectAlreadyClaimedError(
                "The staging object already belongs to a registration operation."
            )

        actual_metadata = await staging.inspect(staged_object.staging_key)

        if actual_metadata.staging_key != staged_object.staging_key:
            raise StagedObjectMetadataMismatchError(
                "Staging backend returned metadata for a different staging object."
            )

        if (
            isinstance(actual_metadata.size_bytes, bool)
            or not isinstance(actual_metadata.size_bytes, int)
            or actual_metadata.size_bytes < 0
        ):
            raise StagedObjectMetadataMismatchError(
                "Staging backend returned invalid size metadata."
            )

        try:
            actual_fingerprint = build_registration_fingerprint(
                project_id=project_id,
                ingestion_batch_id=ingestion_batch_id,
                original_filename=filename,
                original_extension=extension,
                declared_media_type=media_type,
                size_bytes=actual_metadata.size_bytes,
                sha256=actual_metadata.sha256,
                storage_backend=backend,
            )
        except ValueError as exc:
            raise StagedObjectMetadataMismatchError(
                "Staging backend returned invalid content metadata."
            ) from exc

        if actual_fingerprint != fingerprint:
            raise StagedObjectMetadataMismatchError(
                "Staged object content does not match its supplied metadata."
            )

        operation_id = uuid4()

        operation = FileRegistrationOperation(
            id=operation_id,
            project_id=project_id,
            ingestion_batch_id=ingestion_batch_id,
            status=FileRegistrationStatus.PENDING,
            idempotency_key=normalized_idempotency_key,
            request_fingerprint=fingerprint,
            staging_key=staged_object.staging_key,
            original_filename=filename,
            original_extension=extension,
            declared_media_type=media_type,
            size_bytes=actual_metadata.size_bytes,
            sha256=actual_metadata.sha256.lower(),
            storage_backend=backend,
            storage_key=str(operation_id),
        )

        session.add(operation)
        await session.flush()

        return operation
