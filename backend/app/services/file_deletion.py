from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    MalwareScanStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    SecurityAuditAction,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.mixins import FileInspectionMixin
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.security_audit import record_user_action
from backend.app.services.staging_quota import lock_staging_accounting

_PURGE_OPERATION_KEY = "file-purge-v1"
_ACTIVE_PROCESSING_STATUSES = {
    ProcessingOperationStatus.PENDING,
    ProcessingOperationStatus.PROCESSING,
    ProcessingOperationStatus.RETRY_WAIT,
}
_ACTIVE_REGISTRATION_STATUSES = {
    FileRegistrationStatus.PENDING,
    FileRegistrationStatus.PROCESSING,
    FileRegistrationStatus.RETRY_WAIT,
}


class FileDeletionError(RuntimeError):
    """Base exception for a file deletion request."""


class FileDeletionAssetNotFoundError(FileDeletionError):
    """Raised when the requested asset does not exist."""


class FileDeletionIntentCoverageError(FileDeletionError):
    """Raised when a known object has no durable cleanup intent."""


class FileDeletionTransactionError(FileDeletionError):
    """Raised when the service does not own the database transaction."""


class _OutputSetChanged(Exception):
    pass


def _clear_inspection(record: FileInspectionMixin) -> None:
    record.relative_path = None
    record.detected_format = None
    record.detected_media_type = None
    record.file_category = None
    record.extension_mismatch = None
    record.scan_status = MalwareScanStatus.NOT_SCANNED
    record.scan_engine = None
    record.scan_signature = None
    record.scanned_at = None


async def _linked_output_ids(session: AsyncSession, source_id: UUID) -> set[UUID]:
    output_ids = (
        await session.scalars(
            select(XlsxCsvTransformation.output_file_asset_id).where(
                XlsxCsvTransformation.source_file_asset_id == source_id,
                XlsxCsvTransformation.output_file_asset_id.is_not(None),
            )
        )
    ).all()
    return {output_id for output_id in output_ids if output_id is not None}


def _is_backfilled_ready_intent(
    intent: StorageWriteIntent,
    registration: FileRegistrationOperation,
) -> bool:
    """Match only a completed registration that predates durable storage intents.

    Revision d04e2bc597a1 gave such a registration a ready intent and no incoming intent. Uploads
    since then always record when writing started, so without that time the intent was backfilled.
    """

    return (
        registration.status == FileRegistrationStatus.COMPLETED
        and intent.object_kind == StorageWriteIntentObjectKind.STAGING_READY
        and intent.write_started_at is None
    )


def known_staged_size(
    ready: StorageWriteIntent,
    registration: FileRegistrationOperation,
) -> int | None:
    """Return the staged size only if both durable records agree on it.

    The registration size was measured from the staged file at admission, and every later size of
    the ready intent describes that same file. A ready intent purged before sizes were recorded
    has none, and one that disagrees proves nothing, so both stay unknown.
    """

    return ready.size_bytes if ready.size_bytes == registration.size_bytes else None


async def _own_legacy_incoming_intent(
    session: AsyncSession,
    registration_id: UUID,
    staging_key: str,
    asset_id: UUID,
    size_bytes: int | None,
) -> None:
    """Record the missing incoming intent so that the purge also deletes that path.

    It starts as reserved, not purged: releases without intents only logged a failure to remove
    the incoming link after publication, so the file may still exist. It is a hard link to the
    ready file and therefore has the same size. The staging quota counts it only once the ready
    intent is purged, and refuses new uploads while such a size is unknown.
    """

    await session.execute(
        insert(StorageWriteIntent)
        .values(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
            object_key=staging_key,
            size_bytes=size_bytes,
            registration_operation_id=registration_id,
            file_asset_id=asset_id,
        )
        .on_conflict_do_nothing(constraint="uq_storage_write_intents_physical_identity")
    )
    intent = await session.scalar(
        select(StorageWriteIntent)
        .where(
            StorageWriteIntent.backend == "local",
            StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_INCOMING,
            StorageWriteIntent.object_key == staging_key,
        )
        .with_for_update()
    )
    if (
        intent is None
        or intent.registration_operation_id not in (None, registration_id)
        or intent.file_asset_id not in (None, asset_id)
    ):
        raise FileDeletionIntentCoverageError(
            "The incoming staging object of a registered asset belongs to another owner."
        )

    # The physical inventory may already have recorded a leftover file without an owner.
    intent.is_orphan_cleanup = False
    intent.registration_operation_id = registration_id
    intent.file_asset_id = asset_id


async def _verify_intent_coverage(
    session: AsyncSession,
    assets: list[FileAsset],
) -> bool:
    """Check that every object has a cleanup intent; return True if a legacy one was added."""

    repaired = False
    asset_ids = {asset.id for asset in assets}
    transformations = list(
        (
            await session.scalars(
                select(XlsxCsvTransformation).where(
                    (XlsxCsvTransformation.source_file_asset_id.in_(asset_ids))
                    | (XlsxCsvTransformation.output_file_asset_id.in_(asset_ids))
                )
            )
        ).all()
    )
    output_ids = {
        transformation.output_file_asset_id
        for transformation in transformations
        if transformation.output_file_asset_id is not None
    }
    deleted_output_ids = set(
        (
            await session.scalars(
                select(FileAsset.id).where(
                    FileAsset.id.in_(output_ids),
                    FileAsset.status == FileAssetStatus.DELETED,
                )
            )
        ).all()
    )
    required_transformation_ids = {
        transformation.id
        for transformation in transformations
        if transformation.output_file_asset_id is None
        or transformation.output_file_asset_id not in deleted_output_ids
    }

    for asset in assets:
        if asset.storage_backend is None or asset.storage_key is None:
            raise FileDeletionIntentCoverageError("A live asset has incomplete storage metadata.")
        persistent = await session.scalar(
            select(StorageWriteIntent.id).where(
                StorageWriteIntent.backend == asset.storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == asset.storage_key,
                StorageWriteIntent.file_asset_id == asset.id,
                StorageWriteIntent.state.not_in(
                    (StorageWriteIntentState.PURGE_PENDING, StorageWriteIntentState.PURGED)
                ),
            )
        )
        if persistent is None:
            raise FileDeletionIntentCoverageError(
                "A live asset is missing its persistent-storage cleanup intent."
            )

        registration_id = asset.registration_operation_id
        if registration_id is None:
            continue
        registration = await session.get(FileRegistrationOperation, registration_id)
        if registration is None or registration.staging_key is None:
            raise FileDeletionIntentCoverageError(
                "A registered asset is missing its staging-object identity."
            )
        staging_rows = (
            await session.scalars(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.backend == "local",
                    StorageWriteIntent.object_key == registration.staging_key,
                    StorageWriteIntent.object_kind.in_(
                        (
                            StorageWriteIntentObjectKind.STAGING_INCOMING,
                            StorageWriteIntentObjectKind.STAGING_READY,
                        )
                    ),
                    StorageWriteIntent.registration_operation_id == registration_id,
                )
            )
        ).all()
        if len(staging_rows) == 1 and _is_backfilled_ready_intent(staging_rows[0], registration):
            await _own_legacy_incoming_intent(
                session,
                registration_id,
                registration.staging_key,
                asset.id,
                known_staged_size(staging_rows[0], registration),
            )
            repaired = True
        elif len(staging_rows) != 2:
            raise FileDeletionIntentCoverageError(
                "A registered asset is missing one or more staging cleanup intents."
            )

    if transformations:
        covered_ids = set(
            (
                await session.scalars(
                    select(StorageWriteIntent.transformation_id).where(
                        StorageWriteIntent.transformation_id.in_(required_transformation_ids),
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    )
                )
            ).all()
        )
        if covered_ids != required_transformation_ids:
            raise FileDeletionIntentCoverageError(
                "A linked transformation is missing its output cleanup intent."
            )
    return repaired


async def request_file_deletion(
    session: AsyncSession,
    file_asset_id: UUID,
    *,
    actor_user_id: UUID | None,
) -> ProcessingOperation:
    """Atomically tombstone a file and its live generated outputs.

    The actor is None only when a project purge removes the files of a project. The audit trail
    already holds the request that deleted that project.
    """

    if session.in_transaction():
        raise FileDeletionTransactionError("File deletion requires ownership of the transaction.")

    for _attempt in range(3):
        try:
            async with session.begin():
                root_exists = await session.scalar(
                    select(FileAsset.id).where(FileAsset.id == file_asset_id)
                )
                if root_exists is None:
                    raise FileDeletionAssetNotFoundError("The requested file asset does not exist.")

                candidate_ids = await _linked_output_ids(session, file_asset_id)
                candidate_ids.add(file_asset_id)
                assets = list(
                    (
                        await session.scalars(
                            select(FileAsset)
                            .where(FileAsset.id.in_(candidate_ids))
                            .order_by(FileAsset.id)
                            .with_for_update()
                        )
                    ).all()
                )
                by_id = {asset.id: asset for asset in assets}
                root = by_id.get(file_asset_id)
                if root is None:
                    raise FileDeletionAssetNotFoundError("The requested file asset does not exist.")
                current_output_ids = await _linked_output_ids(session, file_asset_id)
                if not current_output_ids.issubset(by_id):
                    raise _OutputSetChanged

                if root.status == FileAssetStatus.DELETED:
                    if root.deletion_operation_id is None:
                        raise FileDeletionError("The tombstone has no durable purge operation.")
                    operation = await session.get(ProcessingOperation, root.deletion_operation_id)
                    if operation is None:
                        raise FileDeletionError("The tombstone purge operation is missing.")
                    return operation

                targets = [asset for asset in assets if asset.status != FileAssetStatus.DELETED]
                staging_repaired = await _verify_intent_coverage(session, targets)

                operation_id = uuid4()
                operation = ProcessingOperation(
                    id=operation_id,
                    file_asset_id=root.id,
                    operation_type=ProcessingOperationType.FILE_PURGE,
                    operation_key=_PURGE_OPERATION_KEY,
                    status=ProcessingOperationStatus.PENDING,
                )
                session.add(operation)
                if actor_user_id is not None:
                    record_user_action(
                        session,
                        SecurityAuditAction.FILE_DELETION_REQUESTED,
                        actor_user_id=actor_user_id,
                        project_id=root.project_id,
                        file_asset_id=root.id,
                    )
                await session.flush()

                processing_operations = list(
                    (
                        await session.scalars(
                            select(ProcessingOperation)
                            .where(ProcessingOperation.file_asset_id.in_([a.id for a in targets]))
                            .order_by(ProcessingOperation.id)
                            .with_for_update()
                        )
                    ).all()
                )
                registration_ids = {
                    asset.registration_operation_id
                    for asset in targets
                    if asset.registration_operation_id is not None
                }
                registrations = list(
                    (
                        await session.scalars(
                            select(FileRegistrationOperation)
                            .where(FileRegistrationOperation.id.in_(registration_ids))
                            .order_by(FileRegistrationOperation.id)
                            .with_for_update()
                        )
                    ).all()
                )

                for processing_operation in processing_operations:
                    if processing_operation.operation_type == ProcessingOperationType.FILE_PURGE:
                        continue
                    if processing_operation.status in _ACTIVE_PROCESSING_STATUSES:
                        processing_operation.status = ProcessingOperationStatus.CANCELLED
                        processing_operation.lease_generation += 1
                        processing_operation.last_attempt_finished_at = func.clock_timestamp()
                    processing_operation.lease_owner = None
                    processing_operation.lease_expires_at = None
                    processing_operation.next_attempt_at = None
                    processing_operation.last_error_code = None
                    processing_operation.last_error = None
                    processing_operation.operation_key = f"deleted-{processing_operation.id}"

                for registration in registrations:
                    if registration.status in _ACTIVE_REGISTRATION_STATUSES:
                        registration.status = FileRegistrationStatus.FAILED
                        registration.lease_generation += 1
                        registration.last_attempt_finished_at = func.clock_timestamp()
                    registration.lease_owner = None
                    registration.lease_expires_at = None
                    registration.next_attempt_at = None
                    registration.last_error_code = None
                    registration.last_error = None
                    registration.idempotency_key = None
                    registration.request_fingerprint = None
                    registration.staging_key = None
                    registration.original_filename = None
                    registration.original_extension = None
                    registration.declared_media_type = None
                    registration.size_bytes = 0
                    registration.sha256 = None
                    registration.storage_backend = None
                    registration.storage_key = None
                    registration.ingestion_batch_id = None
                    _clear_inspection(registration)

                purge_time = func.clock_timestamp()
                for asset in targets:
                    asset.status = FileAssetStatus.DELETED
                    asset.deleted_at = purge_time
                    asset.deletion_operation_id = operation_id
                    asset.original_filename = None
                    asset.original_extension = None
                    asset.declared_media_type = None
                    asset.size_bytes = 0
                    asset.sha256 = None
                    asset.storage_backend = None
                    asset.storage_key = None
                    asset.ingestion_batch_id = None
                    asset.registration_operation_id = None
                    _clear_inspection(asset)

                await session.flush()
                if staging_repaired:
                    await lock_staging_accounting(session)
                return operation
        except _OutputSetChanged:
            continue

    raise FileDeletionError("Generated outputs changed repeatedly during deletion admission.")
