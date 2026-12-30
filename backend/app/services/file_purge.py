from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.csv_extraction import CsvExtraction
from backend.app.models.docx_extraction import DocxExtraction
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionOutcome,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.project_inventory import ProjectInventory
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ModernizationPlan,
    ModernizationRun,
    OutputPackage,
    ReconstructionJob,
    ReconstructionProject,
    ReconstructionRepairAttempt,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.registration_event import RegistrationEvent
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.txt_extraction import TxtExtraction
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction
from backend.app.services.file_deletion import known_staged_size, request_file_deletion
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.staging_quota import lock_staging_accounting
from backend.app.staging.factory import create_staging_backend
from backend.app.storage.factory import create_storage_backend_for


class FilePurgeError(RuntimeError):
    """Base exception for durable file purge failures."""


class FilePurgeLeaseLostError(FilePurgeError):
    """Raised when a purge attempt no longer owns its processing lease."""


class UnsupportedFilePurgeObjectError(FilePurgeError):
    """Raised when an intent names an object kind without a local cleanup path."""


class ProjectPurgePendingError(FilePurgeError):
    """Raised while child file purges have not all reached completion."""


@dataclass(frozen=True, slots=True)
class _IntentSnapshot:
    id: UUID
    backend: str
    object_kind: StorageWriteIntentObjectKind
    object_key: str
    state: StorageWriteIntentState


_INTENT_KIND_ORDER = {
    StorageWriteIntentObjectKind.PERSISTENT_STORAGE: 0,
    StorageWriteIntentObjectKind.STORAGE_TEMPORARY: 1,
    StorageWriteIntentObjectKind.STAGING_INCOMING: 2,
    StorageWriteIntentObjectKind.STAGING_READY: 3,
    StorageWriteIntentObjectKind.STAGING_TEMPORARY: 4,
}


def _intent_order(intent: _IntentSnapshot) -> tuple[str, int, str, str]:
    return (
        intent.backend,
        _INTENT_KIND_ORDER[intent.object_kind],
        intent.object_key,
        str(intent.id),
    )


async def _purge_targets(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> tuple[set[UUID], set[UUID], set[UUID], set[UUID]]:
    target_ids = set(
        (
            await session.scalars(
                select(FileAsset.id)
                .where(
                    FileAsset.deletion_operation_id == claim.operation_id,
                    FileAsset.status == FileAssetStatus.DELETED,
                )
                .order_by(FileAsset.id)
            )
        ).all()
    )
    if claim.file_asset_id not in target_ids:
        raise FilePurgeLeaseLostError("The purge root is no longer assigned to this operation.")
    transformations = list(
        (
            await session.scalars(
                select(XlsxCsvTransformation).where(
                    (XlsxCsvTransformation.source_file_asset_id.in_(target_ids))
                    | (XlsxCsvTransformation.output_file_asset_id.in_(target_ids))
                )
            )
        ).all()
    )
    transformation_ids = {item.id for item in transformations}
    output_ids = {
        item.output_file_asset_id
        for item in transformations
        if item.output_file_asset_id is not None
    }
    output_rows = (
        await session.execute(
            select(FileAsset.id, FileAsset.status, FileAsset.deletion_operation_id).where(
                FileAsset.id.in_(output_ids)
            )
        )
    ).all()
    output_owners = {
        asset_id: (status, operation_id) for asset_id, status, operation_id in output_rows
    }
    purge_transformation_ids: set[UUID] = set()
    for transformation in transformations:
        output_id = transformation.output_file_asset_id
        if output_id is None or output_id in target_ids:
            purge_transformation_ids.add(transformation.id)
            continue
        output_state = output_owners.get(output_id)
        if output_state is None:
            raise FilePurgeError("A linked generated output disappeared during purge.")
        output_status, output_operation_id = output_state
        if output_status != FileAssetStatus.DELETED:
            raise FilePurgeError("A linked generated output was not tombstoned with its source.")
        if output_operation_id == claim.operation_id:
            purge_transformation_ids.add(transformation.id)

    related = list(
        (
            await session.scalars(
                select(StorageWriteIntent).where(
                    or_(
                        StorageWriteIntent.file_asset_id.in_(target_ids),
                        StorageWriteIntent.transformation_id.in_(purge_transformation_ids),
                    )
                )
            )
        ).all()
    )
    registration_ids = {
        intent.registration_operation_id
        for intent in related
        if intent.registration_operation_id is not None
    }
    if registration_ids:
        registration_intents = (
            await session.scalars(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.registration_operation_id.in_(registration_ids)
                )
            )
        ).all()
        related.extend(registration_intents)

    persistent_keys = {
        intent.object_key
        for intent in related
        if intent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE
    }
    if persistent_keys:
        temporary_intents = (
            await session.scalars(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.backend == "local",
                    StorageWriteIntent.object_kind
                    == StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
                    StorageWriteIntent.object_key.in_(
                        [f".upload-{key}.tmp" for key in persistent_keys]
                    ),
                )
            )
        ).all()
        related.extend(temporary_intents)

    unique_intents = {intent.id: intent for intent in related}
    return target_ids, transformation_ids, purge_transformation_ids, set(unique_intents)


async def _current_purge_claim(session: AsyncSession, claim: ProcessingClaim) -> bool:
    if claim.operation_type == ProcessingOperationType.PROJECT_PURGE.value:
        if claim.project_id is None or claim.file_asset_id is not None:
            return False
        operation_id = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.operation_type == ProcessingOperationType.PROJECT_PURGE,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
        )
        project_is_tombstoned = await session.scalar(
            select(Project.id).where(
                Project.id == claim.project_id,
                Project.status == ProjectStatus.DELETING,
            )
        )
        return operation_id is not None and project_is_tombstoned is not None

    operation_id = await session.scalar(
        select(ProcessingOperation.id).where(
            ProcessingOperation.id == claim.operation_id,
            ProcessingOperation.file_asset_id == claim.file_asset_id,
            ProcessingOperation.operation_type == ProcessingOperationType.FILE_PURGE,
            ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
            ProcessingOperation.lease_generation == claim.lease_generation,
            ProcessingOperation.lease_owner == claim.lease_owner,
            ProcessingOperation.lease_expires_at > func.clock_timestamp(),
        )
    )
    root_is_tombstoned = await session.scalar(
        select(FileAsset.id).where(
            FileAsset.id == claim.file_asset_id,
            FileAsset.status == FileAssetStatus.DELETED,
            FileAsset.deletion_operation_id == claim.operation_id,
        )
    )
    return operation_id is not None and root_is_tombstoned is not None


async def _set_intent_purge_pending(
    session_factory: async_sessionmaker[AsyncSession],
    claim: ProcessingClaim,
    intent_id: UUID,
) -> bool:
    async with session_factory() as session, session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent).where(StorageWriteIntent.id == intent_id).with_for_update()
        )
        if intent is None:
            raise FilePurgeError("A required storage intent disappeared during purge.")
        if not await _current_purge_claim(session, claim):
            raise FilePurgeLeaseLostError("The purge lease is no longer current.")
        if intent.state == StorageWriteIntentState.PURGED:
            return False
        intent.state = StorageWriteIntentState.PURGE_PENDING
        if intent.purge_started_at is None:
            intent.purge_started_at = func.clock_timestamp()
        return True


async def _mark_intent_purged(
    session_factory: async_sessionmaker[AsyncSession],
    claim: ProcessingClaim,
    intent_id: UUID,
) -> None:
    async with session_factory() as session, session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent).where(StorageWriteIntent.id == intent_id).with_for_update()
        )
        if intent is None:
            raise FilePurgeError("A required storage intent disappeared during purge.")
        if not await _current_purge_claim(session, claim):
            raise FilePurgeLeaseLostError("The purge lease is no longer current.")
        if intent.state != StorageWriteIntentState.PURGE_PENDING:
            if intent.state == StorageWriteIntentState.PURGED:
                return
            raise FilePurgeError("Storage intent was not closed before physical deletion.")
        intent.state = StorageWriteIntentState.PURGED
        intent.purged_at = func.clock_timestamp()


async def _delete_intent_object(
    intent: _IntentSnapshot,
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    if intent.state == StorageWriteIntentState.PURGED:
        return

    async def before_delete() -> bool:
        return await _set_intent_purge_pending(session_factory, claim, intent.id)

    async def after_delete() -> None:
        await _mark_intent_purged(session_factory, claim, intent.id)

    if intent.object_kind in {
        StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
    }:
        storage = create_storage_backend_for(intent.backend, settings)
        if intent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
            await storage.delete_with_intent(
                intent.object_key,
                before_delete=before_delete,
                after_delete=after_delete,
            )
        else:
            await storage.delete_temporary_with_intent(
                intent.object_key,
                before_delete=before_delete,
                after_delete=after_delete,
            )
        return

    if intent.backend != "local":
        raise UnsupportedFilePurgeObjectError(
            "Only local staging objects are supported by the purge worker."
        )
    staging = create_staging_backend(settings)
    if intent.object_kind == StorageWriteIntentObjectKind.STAGING_READY:
        await staging.delete_ready_with_intent(
            intent.object_key,
            before_delete,
            after_delete,
        )
    elif intent.object_kind == StorageWriteIntentObjectKind.STAGING_INCOMING:
        await staging.delete_incoming_with_intent(
            intent.object_key,
            before_delete,
            after_delete,
        )
    else:
        raise UnsupportedFilePurgeObjectError(
            "The staging temporary object kind has no configured cleanup implementation."
        )


async def _finalize_purge(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    target_ids: set[UUID],
    transformation_ids: set[UUID],
    purge_transformation_ids: set[UUID],
    intent_ids: set[UUID],
) -> None:
    async with session_factory() as session, session.begin():
        assets = list(
            (
                await session.scalars(
                    select(FileAsset)
                    .where(FileAsset.id.in_(target_ids))
                    .order_by(FileAsset.id)
                    .with_for_update()
                )
            ).all()
        )
        if {asset.id for asset in assets} != target_ids or any(
            asset.status != FileAssetStatus.DELETED
            or asset.deletion_operation_id != claim.operation_id
            for asset in assets
        ):
            raise FilePurgeLeaseLostError("A tombstone changed before purge finalization.")

        operations = list(
            (
                await session.scalars(
                    select(ProcessingOperation)
                    .where(ProcessingOperation.file_asset_id.in_(target_ids))
                    .order_by(ProcessingOperation.id)
                    .with_for_update()
                )
            ).all()
        )
        operation = next(
            (item for item in operations if item.id == claim.operation_id),
            None,
        )
        if operation is None or not await _current_purge_claim(session, claim):
            raise FilePurgeLeaseLostError("The purge lease is no longer current.")

        deleted_source_ids = {str(asset_id) for asset_id in target_ids}
        ai_source_filters = [
            AIAnalysis.sources.contains([{"file_id": str(asset_id)}]) for asset_id in target_ids
        ]
        related_ai_rows = (
            await session.execute(
                select(AIAnalysis.id, AIAnalysis.processing_operation_id)
                .where(or_(*ai_source_filters))
                .order_by(AIAnalysis.processing_operation_id)
            )
        ).all()
        related_ai_operation_ids = {row.processing_operation_id for row in related_ai_rows}
        related_ai_operations = list(
            (
                await session.scalars(
                    select(ProcessingOperation)
                    .where(ProcessingOperation.id.in_(related_ai_operation_ids))
                    .order_by(ProcessingOperation.id)
                    .with_for_update()
                )
            ).all()
        )
        ai_analyses = list(
            (
                await session.scalars(
                    select(AIAnalysis)
                    .where(AIAnalysis.id.in_([row.id for row in related_ai_rows]))
                    .order_by(AIAnalysis.id)
                    .with_for_update()
                )
            ).all()
        )
        related_ai_operations_by_id = {item.id: item for item in related_ai_operations}
        for analysis in ai_analyses:
            ai_operation = related_ai_operations_by_id.get(analysis.processing_operation_id)
            if ai_operation is None:
                continue
            if ai_operation.status != ProcessingOperationStatus.CANCELLED:
                ai_operation.lease_generation += 1
                ai_operation.status = ProcessingOperationStatus.CANCELLED
                ai_operation.lease_owner = None
                ai_operation.lease_expires_at = None
                ai_operation.next_attempt_at = None
                ai_operation.last_error_code = "AI_SOURCE_REMOVED"
                ai_operation.last_error = (
                    "A selected source was removed; the analysis result was revoked."
                )
                ai_operation.last_attempt_finished_at = func.clock_timestamp()
            analysis.context_sha256 = None
            analysis.provider = None
            analysis.model = None
            analysis.result = None
            analysis.usage = None
            analysis.sources = [
                source
                for source in analysis.sources
                if str(source.get("file_id")) not in deleted_source_ids
            ]
            analysis.completed_at = None
            analysis.updated_at = func.clock_timestamp()

        transformations = list(
            (
                await session.scalars(
                    select(XlsxCsvTransformation)
                    .where(XlsxCsvTransformation.id.in_(transformation_ids))
                    .order_by(XlsxCsvTransformation.id)
                    .with_for_update()
                )
            ).all()
        )
        linked_operation_ids = {item.processing_operation_id for item in transformations}

        pending_linked_output = await session.scalar(
            select(FileAsset.id)
            .join(
                XlsxCsvTransformation,
                XlsxCsvTransformation.output_file_asset_id == FileAsset.id,
            )
            .where(
                XlsxCsvTransformation.source_file_asset_id.in_(target_ids),
                FileAsset.id.not_in(target_ids),
                FileAsset.status == FileAssetStatus.DELETED,
                FileAsset.deletion_operation_id != claim.operation_id,
                select(ProcessingOperation.id)
                .where(
                    ProcessingOperation.id == FileAsset.deletion_operation_id,
                    ProcessingOperation.status != ProcessingOperationStatus.COMPLETED,
                )
                .exists(),
            )
        )
        if pending_linked_output is not None:
            raise FilePurgeError("A linked output's purge operation is not complete yet.")

        related_intent_ids = set(
            (
                await session.scalars(
                    select(StorageWriteIntent.id).where(
                        or_(
                            StorageWriteIntent.file_asset_id.in_(target_ids),
                            StorageWriteIntent.transformation_id.in_(purge_transformation_ids),
                        )
                    )
                )
            ).all()
        )
        registration_ids = set(
            (
                await session.scalars(
                    select(StorageWriteIntent.registration_operation_id).where(
                        StorageWriteIntent.id.in_(related_intent_ids),
                        StorageWriteIntent.registration_operation_id.is_not(None),
                    )
                )
            ).all()
        )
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

        related_intent_ids.update(
            (
                await session.scalars(
                    select(StorageWriteIntent.id).where(
                        StorageWriteIntent.registration_operation_id.in_(registration_ids)
                    )
                )
            ).all()
        )
        persistent_keys = set(
            (
                await session.scalars(
                    select(StorageWriteIntent.object_key).where(
                        StorageWriteIntent.id.in_(related_intent_ids),
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    )
                )
            ).all()
        )
        if persistent_keys:
            related_intent_ids.update(
                (
                    await session.scalars(
                        select(StorageWriteIntent.id).where(
                            StorageWriteIntent.backend == "local",
                            StorageWriteIntent.object_kind
                            == StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
                            StorageWriteIntent.object_key.in_(
                                [f".upload-{key}.tmp" for key in persistent_keys]
                            ),
                        )
                    )
                ).all()
            )
        intent_ids.update(related_intent_ids)

        locked_intents = list(
            (
                await session.scalars(
                    select(StorageWriteIntent)
                    .where(StorageWriteIntent.id.in_(intent_ids))
                    .order_by(StorageWriteIntent.id)
                    .with_for_update()
                )
            ).all()
        )
        if {intent.id for intent in locked_intents} != intent_ids or any(
            intent.state != StorageWriteIntentState.PURGED for intent in locked_intents
        ):
            raise FilePurgeError("Not every physical-object intent is conclusively purged.")

        for transformation in transformations:
            transformation.worksheet_id = None
            transformation.idempotency_key = None
        await session.flush()

        for extraction_model in (
            PdfExtraction,
            DocxExtraction,
            XlsxExtraction,
            CsvExtraction,
            TxtExtraction,
        ):
            await session.execute(
                delete(extraction_model).where(extraction_model.file_asset_id.in_(target_ids))
            )
        await session.execute(
            delete(ProjectInventory).where(ProjectInventory.file_asset_id.in_(target_ids))
        )

        await session.execute(
            delete(StorageWriteIntent).where(StorageWriteIntent.id.in_(intent_ids))
        )
        if registrations:
            await session.execute(
                delete(RegistrationEvent).where(
                    RegistrationEvent.operation_id.in_(registration_ids)
                )
            )
            await session.execute(
                delete(FileRegistrationOperation).where(
                    FileRegistrationOperation.id.in_(registration_ids)
                )
            )
        await session.execute(
            delete(ProcessingOperation).where(
                ProcessingOperation.file_asset_id.in_(target_ids),
                ProcessingOperation.id != claim.operation_id,
                ProcessingOperation.id.not_in(linked_operation_ids),
            )
        )

        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()


async def purge_file_asset(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Purge all physical objects and derived records for one tombstone operation."""

    if claim.operation_type != ProcessingOperationType.FILE_PURGE.value:
        raise ValueError("File purge requires a FILE_PURGE processing claim.")

    async with session_factory() as session:
        (
            target_ids,
            transformation_ids,
            _purge_transformation_ids,
            intent_ids,
        ) = await _purge_targets(session, claim)
        intent_rows = (
            await session.scalars(
                select(StorageWriteIntent).where(StorageWriteIntent.id.in_(intent_ids))
            )
        ).all()
        intents = [
            _IntentSnapshot(
                id=intent.id,
                backend=intent.backend,
                object_kind=intent.object_kind,
                object_key=intent.object_key,
                state=intent.state,
            )
            for intent in intent_rows
        ]

    for intent in sorted(intents, key=_intent_order):
        await _delete_intent_object(intent, claim, session_factory, settings)

    await _finalize_purge(
        claim,
        session_factory,
        target_ids,
        transformation_ids,
        _purge_transformation_ids,
        intent_ids,
    )


async def _own_unfinished_legacy_incoming(
    session: AsyncSession,
    registrations: list[FileRegistrationOperation],
) -> bool:
    """Add the incoming intents that registrations older than durable intents never had.

    The purge deletes only recorded objects, and an old release may have left an incoming link.
    Registrations with a file are covered when that file's deletion is requested.
    """

    by_id = {registration.id: registration for registration in registrations}
    ready_intents = (
        await session.scalars(
            select(StorageWriteIntent).where(
                StorageWriteIntent.registration_operation_id.in_(by_id),
                StorageWriteIntent.backend == "local",
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
                StorageWriteIntent.write_started_at.is_(None),
                StorageWriteIntent.file_asset_id.is_(None),
            )
        )
    ).all()
    values = [
        {
            "backend": "local",
            "object_kind": StorageWriteIntentObjectKind.STAGING_INCOMING,
            "object_key": ready.object_key,
            "size_bytes": known_staged_size(ready, by_id[ready.registration_operation_id]),
            "registration_operation_id": ready.registration_operation_id,
        }
        for ready in ready_intents
        if ready.registration_operation_id is not None
    ]
    if not values:
        return False
    # An existing intent already accounts for the path, whoever owns it.
    await session.execute(
        insert(StorageWriteIntent)
        .values(values)
        .on_conflict_do_nothing(constraint="uq_storage_write_intents_physical_identity")
    )
    return True


async def _prepare_project_purge(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
) -> tuple[set[UUID], set[UUID]]:
    if claim.project_id is None or claim.file_asset_id is not None:
        raise FilePurgeError("A project purge claim must have only a parent-project identity.")
    async with session_factory() as session, session.begin():
        project = await session.scalar(select(Project).where(Project.id == claim.project_id))
        if project is None or project.status != ProjectStatus.DELETING:
            raise FilePurgeLeaseLostError("The parent-project deletion tombstone changed.")
        if not await _current_purge_claim(session, claim):
            raise FilePurgeLeaseLostError("The project purge lease is no longer current.")

        reconstruction_jobs = list(
            (
                await session.scalars(
                    select(ReconstructionJob)
                    .join(
                        ReconstructionProject,
                        ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
                    )
                    .where(ReconstructionProject.project_id == claim.project_id)
                    .order_by(ReconstructionJob.id)
                    .with_for_update(of=ReconstructionJob)
                )
            ).all()
        )
        for job in reconstruction_jobs:
            generation_operations = list(
                (
                    await session.scalars(
                        select(ProcessingOperation)
                        .where(
                            ProcessingOperation.reconstruction_job_id == job.id,
                            ProcessingOperation.operation_type.in_(
                                {
                                    ProcessingOperationType.RECONSTRUCTION_GENERATION,
                                    ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                                    ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                                }
                            ),
                            ProcessingOperation.status.in_(
                                {
                                    ProcessingOperationStatus.PENDING,
                                    ProcessingOperationStatus.PROCESSING,
                                    ProcessingOperationStatus.RETRY_WAIT,
                                }
                            ),
                        )
                        .order_by(ProcessingOperation.id)
                        .with_for_update()
                    )
                ).all()
            )
            for operation in generation_operations:
                if operation.status == ProcessingOperationStatus.PROCESSING:
                    operation.lease_generation += 1
                operation.status = ProcessingOperationStatus.CANCELLED
                operation.lease_owner = None
                operation.lease_expires_at = None
                operation.next_attempt_at = None
                operation.last_error_code = "PARENT_PROJECT_DELETION"
                operation.last_error = "The parent project entered deletion and purge."
                operation.last_attempt_finished_at = func.clock_timestamp()
            if job.status not in {
                ReconstructionJobStatus.QUEUED,
                ReconstructionJobStatus.RUNNING,
            }:
                continue
            running_checkpoints = list(
                (
                    await session.scalars(
                        select(ReconstructionStageCheckpoint)
                        .where(
                            ReconstructionStageCheckpoint.reconstruction_job_id == job.id,
                            ReconstructionStageCheckpoint.status
                            == ReconstructionCheckpointStatus.RUNNING,
                        )
                        .order_by(ReconstructionStageCheckpoint.stage)
                        .with_for_update()
                    )
                ).all()
            )
            for checkpoint in running_checkpoints:
                session.add(
                    ReconstructionStageAttempt(
                        reconstruction_job_id=job.id,
                        stage=checkpoint.stage,
                        attempt_number=checkpoint.attempt_count,
                        error_code="PARENT_PROJECT_DELETION",
                        error="The parent project entered deletion and purge.",
                        failed_at=func.clock_timestamp(),
                    )
                )
                checkpoint.status = ReconstructionCheckpointStatus.FAILED
                checkpoint.last_error_code = "PARENT_PROJECT_DELETION"
                checkpoint.last_error = "The parent project entered deletion and purge."
                checkpoint.finished_at = func.clock_timestamp()
            job.status = ReconstructionJobStatus.CANCELED
            job.outcome = ReconstructionOutcome.CANCELED
            job.current_stage = None

        registrations = list(
            (
                await session.scalars(
                    select(FileRegistrationOperation)
                    .where(FileRegistrationOperation.project_id == claim.project_id)
                    .order_by(FileRegistrationOperation.id)
                    .with_for_update()
                )
            ).all()
        )
        for registration in registrations:
            if registration.status in {
                FileRegistrationStatus.PENDING,
                FileRegistrationStatus.PROCESSING,
                FileRegistrationStatus.RETRY_WAIT,
            }:
                if registration.status == FileRegistrationStatus.PROCESSING:
                    registration.lease_generation += 1
                registration.status = FileRegistrationStatus.FAILED
                registration.lease_owner = None
                registration.lease_expires_at = None
                registration.next_attempt_at = None
                registration.last_error_code = "PARENT_PROJECT_DELETION_REQUESTED"
                registration.last_error = "The parent project entered deletion and purge."
                registration.last_attempt_finished_at = func.clock_timestamp()

        asset_ids = set(
            (
                await session.scalars(
                    select(FileAsset.id)
                    .where(FileAsset.project_id == claim.project_id)
                    .order_by(FileAsset.id)
                )
            ).all()
        )
        registration_ids = {registration.id for registration in registrations}
        if await _own_unfinished_legacy_incoming(session, registrations):
            await session.flush()
            await lock_staging_accounting(session)
        return asset_ids, registration_ids


async def _request_child_asset_purges(
    asset_ids: set[UUID],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    for asset_id in sorted(asset_ids):
        async with session_factory() as session:
            await request_file_deletion(session, asset_id, actor_user_id=None)


async def _project_intents(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    registration_ids: set[UUID],
) -> tuple[set[UUID], list[_IntentSnapshot]]:
    async with session_factory() as session:
        child_assets = set(
            (
                await session.scalars(
                    select(FileAsset.id).where(FileAsset.project_id == claim.project_id)
                )
            ).all()
        )
        live_assets = set(
            (
                await session.scalars(
                    select(FileAsset.id).where(
                        FileAsset.project_id == claim.project_id,
                        FileAsset.status != FileAssetStatus.DELETED,
                    )
                )
            ).all()
        )
        if live_assets:
            raise ProjectPurgePendingError("The parent project still has live file assets.")

        if child_assets:
            unfinished_file_purges = await session.scalar(
                select(ProcessingOperation.id)
                .where(
                    ProcessingOperation.file_asset_id.in_(child_assets),
                    ProcessingOperation.operation_type == ProcessingOperationType.FILE_PURGE,
                    ProcessingOperation.status != ProcessingOperationStatus.COMPLETED,
                )
                .limit(1)
            )
            if unfinished_file_purges is not None:
                raise ProjectPurgePendingError("Child file purges have not completed yet.")

        registration_ids.update(
            (
                await session.scalars(
                    select(FileRegistrationOperation.id).where(
                        FileRegistrationOperation.project_id == claim.project_id
                    )
                )
            ).all()
        )
        conditions = [StorageWriteIntent.project_id == claim.project_id]
        if registration_ids:
            conditions.append(StorageWriteIntent.registration_operation_id.in_(registration_ids))
        related = list(
            (await session.scalars(select(StorageWriteIntent).where(or_(*conditions)))).all()
        )
        persistent_keys = {
            intent.object_key
            for intent in related
            if intent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE
        }
        if persistent_keys:
            related.extend(
                (
                    await session.scalars(
                        select(StorageWriteIntent).where(
                            StorageWriteIntent.backend == "local",
                            StorageWriteIntent.object_kind
                            == StorageWriteIntentObjectKind.STORAGE_TEMPORARY,
                            StorageWriteIntent.object_key.in_(
                                [f".upload-{key}.tmp" for key in persistent_keys]
                            ),
                        )
                    )
                ).all()
            )
        unique = {intent.id: intent for intent in related}
        if any(intent.state == StorageWriteIntentState.WRITING for intent in unique.values()):
            raise ProjectPurgePendingError("A parent-project storage write is still in progress.")
        snapshots = [
            _IntentSnapshot(
                id=intent.id,
                backend=intent.backend,
                object_kind=intent.object_kind,
                object_key=intent.object_key,
                state=intent.state,
            )
            for intent in unique.values()
        ]
        return set(unique), snapshots


async def _finalize_project_purge(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    intent_ids: set[UUID],
    registration_ids: set[UUID],
) -> None:
    async with session_factory() as session, session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == claim.project_id).with_for_update()
        )
        if project is None or project.status != ProjectStatus.DELETING:
            raise FilePurgeLeaseLostError("The parent-project deletion tombstone changed.")
        if not await _current_purge_claim(session, claim):
            raise FilePurgeLeaseLostError("The project purge lease is no longer current.")

        remaining_assets = await session.scalar(
            select(FileAsset.id)
            .where(
                FileAsset.project_id == claim.project_id,
                FileAsset.status != FileAssetStatus.DELETED,
            )
            .limit(1)
        )
        if remaining_assets is not None:
            raise ProjectPurgePendingError("The parent project still has live file assets.")

        active_jobs = await session.scalar(
            select(ReconstructionJob.id)
            .join(
                ReconstructionProject,
                ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
            )
            .where(
                ReconstructionProject.project_id == claim.project_id,
                ReconstructionJob.status.in_(
                    {ReconstructionJobStatus.QUEUED, ReconstructionJobStatus.RUNNING}
                ),
            )
            .limit(1)
        )
        if active_jobs is not None:
            raise ProjectPurgePendingError(
                "A reconstruction workflow is still active for the project."
            )
        active_generation_operations = await session.scalar(
            select(ProcessingOperation.id)
            .where(
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.operation_type.in_(
                    {
                        ProcessingOperationType.RECONSTRUCTION_GENERATION,
                        ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                        ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                    }
                ),
                ProcessingOperation.status.in_(
                    {
                        ProcessingOperationStatus.PENDING,
                        ProcessingOperationStatus.PROCESSING,
                        ProcessingOperationStatus.RETRY_WAIT,
                    }
                ),
            )
            .limit(1)
        )
        if active_generation_operations is not None:
            raise ProjectPurgePendingError(
                "A reconstruction processing operation is still active for the project."
            )

        modernization_run_ids = select(ModernizationRun.id).where(
            ModernizationRun.parent_project_id == claim.project_id
        )
        await session.execute(
            update(ProcessingOperation)
            .where(
                ProcessingOperation.modernization_run_id.in_(modernization_run_ids),
                ProcessingOperation.status.in_(
                    {
                        ProcessingOperationStatus.PENDING,
                        ProcessingOperationStatus.PROCESSING,
                        ProcessingOperationStatus.RETRY_WAIT,
                    }
                ),
            )
            .values(
                status=ProcessingOperationStatus.CANCELLED,
                lease_generation=ProcessingOperation.lease_generation + 1,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=None,
                last_error_code="PARENT_PROJECT_DELETION",
                last_error="Parent-project deletion canceled modernization processing.",
                last_attempt_finished_at=func.clock_timestamp(),
            )
        )
        await session.execute(
            update(ModernizationRun)
            .where(
                ModernizationRun.parent_project_id == claim.project_id,
                ModernizationRun.status.in_(
                    {ModernizationRunStatus.QUEUED, ModernizationRunStatus.RUNNING}
                ),
            )
            .values(
                status=ModernizationRunStatus.CANCELED,
                outcome=ModernizationOutcome.CANCELED,
                last_error_code="PARENT_PROJECT_DELETION",
                last_error="Parent-project deletion canceled modernization processing.",
            )
        )

        active_registrations = await session.scalar(
            select(FileRegistrationOperation.id)
            .where(
                FileRegistrationOperation.project_id == claim.project_id,
                FileRegistrationOperation.status.in_(
                    {
                        FileRegistrationStatus.PENDING,
                        FileRegistrationStatus.PROCESSING,
                        FileRegistrationStatus.RETRY_WAIT,
                    }
                ),
            )
            .limit(1)
        )
        if active_registrations is not None:
            raise ProjectPurgePendingError("A file registration is still active for the project.")

        intents = (
            list(
                (
                    await session.scalars(
                        select(StorageWriteIntent)
                        .where(StorageWriteIntent.id.in_(intent_ids))
                        .order_by(StorageWriteIntent.id)
                        .with_for_update()
                    )
                ).all()
            )
            if intent_ids
            else []
        )
        if {intent.id for intent in intents} != intent_ids or any(
            intent.state != StorageWriteIntentState.PURGED for intent in intents
        ):
            raise FilePurgeError("Not every parent-project storage object is conclusively purged.")

        await session.execute(
            delete(ModernizationPlan).where(
                ModernizationPlan.modernization_run_id.in_(modernization_run_ids)
            )
        )
        await session.execute(
            delete(ProcessingOperation).where(
                ProcessingOperation.modernization_run_id.in_(modernization_run_ids)
            )
        )
        await session.execute(
            delete(ModernizationRun).where(ModernizationRun.parent_project_id == claim.project_id)
        )
        await session.execute(
            delete(OutputPackage).where(OutputPackage.parent_project_id == claim.project_id)
        )
        await session.execute(
            delete(GeneratedProjectValidationResult).where(
                GeneratedProjectValidationResult.parent_project_id == claim.project_id
            )
        )
        await session.execute(
            delete(ReconstructionRepairAttempt).where(
                ReconstructionRepairAttempt.parent_project_id == claim.project_id
            )
        )
        revision_ids = list(
            (
                await session.scalars(
                    select(GeneratedProjectRevision.id)
                    .where(GeneratedProjectRevision.parent_project_id == claim.project_id)
                    .order_by(GeneratedProjectRevision.revision_number.desc())
                    .with_for_update()
                )
            ).all()
        )
        for revision_id in revision_ids:
            await session.execute(
                delete(GeneratedProjectRevision).where(GeneratedProjectRevision.id == revision_id)
            )
        if intent_ids:
            await session.execute(
                delete(StorageWriteIntent).where(StorageWriteIntent.id.in_(intent_ids))
            )
        await session.execute(
            delete(RegistrationEvent).where(RegistrationEvent.project_id == claim.project_id)
        )
        # Registrations without a file are still referenced by their intents until here.
        if registration_ids:
            await session.execute(
                delete(FileRegistrationOperation).where(
                    FileRegistrationOperation.id.in_(registration_ids)
                )
            )
        # Their names come from the user, and no file refers to them any more.
        await session.execute(
            delete(IngestionBatch).where(IngestionBatch.project_id == claim.project_id)
        )
        project.status = ProjectStatus.DELETED
        project.deleted_at = func.clock_timestamp()
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.project_id == claim.project_id,
            )
            .with_for_update()
        )
        if operation is None:
            raise FilePurgeLeaseLostError("The project purge operation disappeared.")
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()


async def purge_project(
    claim: ProcessingClaim,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    """Purge a tombstoned parent project through the existing file-purge worker."""

    if claim.operation_type != ProcessingOperationType.PROJECT_PURGE.value:
        raise ValueError("Project purge requires a PROJECT_PURGE processing claim.")
    asset_ids, registration_ids = await _prepare_project_purge(claim, session_factory)
    await _request_child_asset_purges(asset_ids, session_factory)
    intent_ids, intents = await _project_intents(claim, session_factory, registration_ids)
    for intent in sorted(intents, key=_intent_order):
        await _delete_intent_object(intent, claim, session_factory, settings)
    await _finalize_project_purge(claim, session_factory, intent_ids, registration_ids)
