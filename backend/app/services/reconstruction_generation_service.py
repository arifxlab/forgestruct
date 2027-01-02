"""Workflow-owned generation and immutable archive publication."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    ReconstructionCheckpointStatus,
    ReconstructionOutcome,
    ReconstructionStage,
    StorageWriteIntentState,
)
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    OutputPackage,
    ReconstructionJob,
    ReconstructionPlan,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_storage_quota import ProjectStorageQuotaExceededError
from backend.app.services.reconstruction_generation import (
    GENERATOR_VERSION,
    MAX_ARCHIVE_BYTES,
    GeneratedProjectBuild,
    GenerationLineage,
    ReconstructionGenerationError,
    ReconstructionSourceRejectedError,
    build_generated_project_from_inventory,
    verify_generated_project_archive,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryError,
    coordinate_reconstruction_inventory,
)
from backend.app.services.reconstruction_workflow import (
    GeneratedProjectRepair,
    ReconstructionGenerationArtifactError,
    ReconstructionStageTransitionError,
    begin_reconstruction_stage,
    bind_reconstruction_generation_processing_claim,
    fail_reconstruction_job_after_stage,
    fail_reconstruction_stage,
    finalize_generated_project_revision,
    get_analysis_report_revision,
    get_reconstruction_plan_revision,
    require_current_reconstruction_attempt,
    reserve_generated_project_storage_intents,
    transition_generated_project_storage_intent,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend
from backend.app.validation.policy import (
    ValidationLimitExceededError,
    ValidationLimits,
    check_input_sizes,
)


def validation_limits(settings: Settings) -> ValidationLimits:
    """Return the size limits of the checks that every generated project must pass."""

    return ValidationLimits(
        max_request_bytes=settings.validation_broker_max_request_bytes,
        max_files=settings.validation_max_files,
        max_file_bytes=settings.validation_max_file_bytes,
        max_source_bytes=settings.validation_max_source_bytes,
        max_manifest_bytes=settings.validation_max_manifest_bytes,
        max_output_bytes=settings.validation_max_response_bytes,
    )


def _require_publishable(result: GeneratedProjectBuild, settings: Settings) -> None:
    """Refuse a project that is blank, or too large for its checks, before anything is stored."""

    if result.unusable is not None:
        raise result.unusable
    files = result.manifest["files"]
    try:
        check_input_sizes(
            {path: entry["size_bytes"] for path, entry in files.items()},
            validation_limits(settings),
        )
    except ValidationLimitExceededError as error:
        raise ReconstructionSourceRejectedError(
            f"GENERATED_PROJECT_{error.limit.upper()}_LIMIT_EXCEEDED",
            f"{error} ForgeStruct checks each rebuilt project in an isolated container with this "
            "limit. Make the source smaller and upload it again. A retry of the same files fails "
            "again.",
        ) from error


@dataclass(frozen=True, slots=True)
class _GenerationStorageIdentity:
    revision_id: UUID
    archive_intent_id: UUID
    archive_storage_key: str
    manifest_intent_id: UUID
    manifest_storage_key: str


def _storage_identity(
    job_id: UUID, attempt_number: int, purpose: str = ""
) -> _GenerationStorageIdentity:
    revision_id = uuid5(job_id, f"forgestruct:m12.6:{GENERATOR_VERSION}:{attempt_number}{purpose}")
    return _GenerationStorageIdentity(
        revision_id=revision_id,
        archive_intent_id=uuid5(revision_id, "archive-write-intent"),
        archive_storage_key=str(uuid5(revision_id, "archive-object")),
        manifest_intent_id=uuid5(revision_id, "manifest-write-intent"),
        manifest_storage_key=str(uuid5(revision_id, "manifest-object")),
    )


def _lineage_from_records(
    job: ReconstructionJob,
    parent_project_id: UUID,
    report: AnalysisReport,
    plan: ReconstructionPlan,
) -> GenerationLineage:
    return GenerationLineage(
        job_id=job.id,
        parent_project_id=parent_project_id,
        source_manifest_sha256=job.manifest_sha256,
        report_id=report.id,
        report_revision=report.revision,
        report_sha256=report.content_sha256,
        report_payload_schema_version=report.payload_schema_version,
        report_canonicalization_version=report.canonicalization_version,
        plan_id=plan.id,
        plan_revision=plan.revision,
        plan_sha256=plan.content_sha256,
        plan_payload_schema_version=plan.payload_schema_version,
        plan_canonicalization_version=plan.canonicalization_version,
        strategy=job.strategy.value,
    )


@dataclass(frozen=True, slots=True)
class _CleanupFence:
    """The stage attempt that may delete the objects of the attempts before it."""

    job_id: UUID
    stage: ReconstructionStage
    attempt_number: int


async def _set_storage_intent_for_cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    intent_id: UUID,
    *,
    after_delete: bool,
    fence: _CleanupFence | None = None,
) -> bool:
    async with session_factory() as session, session.begin():
        if fence is not None:
            await require_current_reconstruction_attempt(
                session,
                job_id=fence.job_id,
                stage=fence.stage,
                attempt_number=fence.attempt_number,
            )
        project_id = await session.scalar(
            select(StorageWriteIntent.project_id).where(StorageWriteIntent.id == intent_id)
        )
        if project_id is None:
            return False
        await session.scalar(select(Project).where(Project.id == project_id).with_for_update())
        intent = await session.scalar(
            select(StorageWriteIntent).where(StorageWriteIntent.id == intent_id).with_for_update()
        )
        if intent is None:
            return False
        published_artifact = await session.scalar(
            select(GeneratedProjectRevision.id).where(
                (GeneratedProjectRevision.archive_write_intent_id == intent_id)
                | (GeneratedProjectRevision.manifest_write_intent_id == intent_id)
            )
        )
        if published_artifact is None:
            published_artifact = await session.scalar(
                select(OutputPackage.id).where(OutputPackage.package_write_intent_id == intent_id)
            )
        if published_artifact is not None:
            return False
        if intent.state == StorageWriteIntentState.PURGED:
            return False
        if after_delete:
            if intent.state != StorageWriteIntentState.PURGE_PENDING:
                raise ReconstructionGenerationArtifactError(
                    "Unpublished generated storage was not closed before deletion."
                )
            intent.state = StorageWriteIntentState.PURGED
            intent.purged_at = func.clock_timestamp()
        else:
            intent.state = StorageWriteIntentState.PURGE_PENDING
            if intent.purge_started_at is None:
                intent.purge_started_at = func.clock_timestamp()
        return True


async def _cleanup_unpublished_intent(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    intent: StorageWriteIntent,
    *,
    fence: _CleanupFence | None = None,
) -> None:
    async def before_delete() -> bool:
        return await _set_storage_intent_for_cleanup(
            session_factory,
            intent.id,
            after_delete=False,
            fence=fence,
        )

    # Not fenced: once the object is gone, its intent must say so whoever deleted it. This changes
    # only the intent of that one obsolete object, never the job, stage, operation or publication.
    async def after_delete() -> None:
        await _set_storage_intent_for_cleanup(
            session_factory,
            intent.id,
            after_delete=True,
        )

    await storage.delete_with_intent(
        intent.object_key,
        before_delete=before_delete,
        after_delete=after_delete,
    )


async def _cleanup_old_unpublished_intents(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    fence: _CleanupFence,
    keep_storage_keys: set[str],
) -> None:
    """Delete what earlier attempts of this job stored but never published.

    Each deletion first proves that this attempt still owns the stage. A worker that was paused
    here while a newer attempt took over would otherwise mistake that attempt's objects for old
    ones. The proof's database locks end before the object is deleted, so they do not protect the
    deletion itself. A takeover in between is harmless for another reason: storage keys belong to
    one attempt, so an object that was obsolete when the proof passed can never become current.
    """

    async with session_factory() as session:
        stale_intents = list(
            (
                await session.scalars(
                    select(StorageWriteIntent)
                    .where(
                        StorageWriteIntent.reconstruction_job_id == fence.job_id,
                        StorageWriteIntent.object_key.notin_(keep_storage_keys),
                    )
                    .order_by(StorageWriteIntent.id)
                )
            ).all()
        )
    for intent in stale_intents:
        await _cleanup_unpublished_intent(session_factory, storage, intent, fence=fence)


async def _store_with_fenced_intent(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    *,
    job_id: UUID,
    attempt_number: int,
    stage: ReconstructionStage,
    parent_project_id: UUID,
    intent_id: UUID,
    storage_key: str,
    source_path: Path,
    expected_size: int,
    expected_sha256: str,
) -> None:
    async def before_write() -> None:
        async with session_factory() as session:
            await transition_generated_project_storage_intent(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                stage=stage,
                parent_project_id=parent_project_id,
                intent_id=intent_id,
                state=StorageWriteIntentState.WRITING,
            )

    async def after_write() -> None:
        async with session_factory() as session:
            await transition_generated_project_storage_intent(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                stage=stage,
                parent_project_id=parent_project_id,
                intent_id=intent_id,
                state=StorageWriteIntentState.PUBLISHED,
            )

    metadata = await storage.store_with_intent(
        source_path,
        storage_key,
        before_write=before_write,
        after_write=after_write,
    )
    if (
        metadata.storage_key != storage_key
        or metadata.size_bytes != expected_size
        or metadata.sha256 != expected_sha256
    ):
        raise ReconstructionGenerationArtifactError(
            "Published generated storage bytes do not match the verified output."
        )


async def _copy_verified_revision_archive(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    revision_id: UUID,
    directory: Path,
) -> tuple[GeneratedProjectRevision, Path]:
    """Copy a published archive into the directory and verify the copy."""

    async with session_factory() as session:
        revision = await session.get(GeneratedProjectRevision, revision_id)
        if revision is None:
            raise ReconstructionGenerationArtifactError(
                "The completed generation checkpoint has no published revision."
            )
        intents = list(
            (
                await session.scalars(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.id.in_(
                            (revision.archive_write_intent_id, revision.manifest_write_intent_id)
                        )
                    )
                )
            ).all()
        )
    intents_by_id = {intent.id: intent for intent in intents}
    archive_intent = intents_by_id.get(revision.archive_write_intent_id)
    manifest_intent = intents_by_id.get(revision.manifest_write_intent_id)
    if (
        archive_intent is None
        or manifest_intent is None
        or archive_intent.state != StorageWriteIntentState.PUBLISHED
        or manifest_intent.state != StorageWriteIntentState.PUBLISHED
    ):
        raise ReconstructionGenerationArtifactError(
            "Published generated storage intents are missing or incomplete."
        )
    archive_metadata = await storage.inspect(archive_intent.object_key)
    manifest_metadata = await storage.inspect(manifest_intent.object_key)
    if (
        archive_metadata.size_bytes != revision.archive_size_bytes
        or archive_metadata.sha256 != revision.archive_sha256
        or manifest_metadata.size_bytes != revision.manifest_size_bytes
        or manifest_metadata.sha256 != revision.file_manifest_sha256
        or archive_metadata.size_bytes > MAX_ARCHIVE_BYTES
    ):
        raise ReconstructionGenerationArtifactError(
            "Published generated archive integrity verification failed."
        )
    archive_path = directory / "project.zip"
    manifest_path = directory / "manifest.json"
    await storage.copy_to(archive_intent.object_key, archive_path)
    await storage.copy_to(manifest_intent.object_key, manifest_path)
    manifest_bytes = await asyncio.to_thread(manifest_path.read_bytes)
    try:
        manifest = json.loads(manifest_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReconstructionGenerationArtifactError(
            "Published generated manifest is malformed."
        ) from error
    if manifest != revision.file_manifest:
        raise ReconstructionGenerationArtifactError(
            "Published generated manifest differs from its immutable record."
        )
    await asyncio.to_thread(verify_generated_project_archive, archive_path, manifest)
    return revision, archive_path


async def _load_verified_revision_archive(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    revision_id: UUID,
) -> tuple[GeneratedProjectRevision, bytes]:
    with TemporaryDirectory(prefix="forgestruct-generation-verify-") as temporary_directory:
        revision, archive_path = await _copy_verified_revision_archive(
            session_factory, storage, revision_id, Path(temporary_directory)
        )
        return revision, await asyncio.to_thread(archive_path.read_bytes)


async def _verify_published_revision(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    revision_id: UUID,
) -> GeneratedProjectRevision:
    revision, _archive_bytes = await _load_verified_revision_archive(
        session_factory,
        storage,
        revision_id,
    )
    return revision


async def load_generated_project_archive(
    session_factory: async_sessionmaker[AsyncSession],
    revision_id: UUID,
    *,
    settings: Settings | None = None,
) -> tuple[GeneratedProjectRevision, bytes]:
    """Load a published archive only after checking storage and embedded manifest integrity."""

    effective_settings = settings or get_settings()
    storage = create_storage_backend_for(effective_settings.storage_backend, effective_settings)
    return await _load_verified_revision_archive(session_factory, storage, revision_id)


async def copy_generated_project_archive(
    session_factory: async_sessionmaker[AsyncSession],
    revision_id: UUID,
    directory: Path,
    *,
    settings: Settings,
) -> tuple[GeneratedProjectRevision, Path]:
    """Copy a published archive with the same checks, without holding it in memory."""

    storage = create_storage_backend_for(settings.storage_backend, settings)
    return await _copy_verified_revision_archive(session_factory, storage, revision_id, directory)


async def _record_generation_failure(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt_number: int,
    error: Exception,
) -> None:
    message = "Faithful project generation failed; no artifact was published."
    if isinstance(error, ReconstructionSourceRejectedError):
        error_code, message = error.error_code, str(error)
    elif isinstance(error, ProjectStorageQuotaExceededError):
        error_code = "PROJECT_STORAGE_QUOTA_EXCEEDED"
    elif isinstance(error, ReconstructionInventoryError):
        error_code = "GENERATION_SOURCE_INVENTORY_FAILED"
    elif isinstance(error, ReconstructionGenerationError):
        error_code = "GENERATION_INPUT_INVALID"
    else:
        error_code = "GENERATION_FAILED"
    async with session_factory() as session:
        try:
            await fail_reconstruction_stage(
                session,
                job_id=job_id,
                stage=ReconstructionStage.GENERATION,
                attempt_number=attempt_number,
                error_code=error_code,
                error=message,
            )
            await fail_reconstruction_job_after_stage(
                session,
                job_id=job_id,
                stage=ReconstructionStage.GENERATION,
                attempt_number=attempt_number,
                permanent=isinstance(
                    error,
                    (
                        ProjectStorageQuotaExceededError,
                        ReconstructionGenerationError,
                        ReconstructionGenerationArtifactError,
                        ReconstructionInventoryError,
                    ),
                ),
            )
        except ReconstructionStageTransitionError:
            return


class GeneratedStorageCleanupPendingError(ReconstructionGenerationArtifactError):
    """Publication failed, and some objects that it stored could not be deleted yet."""

    def __init__(self, publication_error: Exception) -> None:
        super().__init__("Generation failed and unpublished object cleanup remains pending.")
        self.publication_error = publication_error


async def _publish_build(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    settings: Settings,
    result: GeneratedProjectBuild,
    identity: _GenerationStorageIdentity,
    *,
    job_id: UUID,
    attempt_number: int,
    parent_project_id: UUID,
    repair: GeneratedProjectRepair | None = None,
) -> GeneratedProjectRevision:
    """Store and publish one build under the fence of its stage, or remove what was stored."""

    stage = ReconstructionStage.GENERATION if repair is None else ReconstructionStage.VALIDATION
    reserved_intents: tuple[StorageWriteIntent, StorageWriteIntent] | None = None
    try:
        async with session_factory() as session:
            reserved_intents = await reserve_generated_project_storage_intents(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                stage=stage,
                revision_id=identity.revision_id,
                parent_project_id=parent_project_id,
                storage_backend=settings.storage_backend,
                archive_intent_id=identity.archive_intent_id,
                archive_storage_key=identity.archive_storage_key,
                archive_size_bytes=len(result.archive_bytes),
                manifest_intent_id=identity.manifest_intent_id,
                manifest_storage_key=identity.manifest_storage_key,
                manifest_size_bytes=len(result.manifest_bytes),
                quota_bytes=settings.storage_project_quota_bytes,
                total_quota_bytes=settings.storage_total_quota_bytes,
            )
        with TemporaryDirectory(prefix="forgestruct-generation-") as temporary_directory:
            archive_path = Path(temporary_directory) / "project.zip"
            manifest_path = Path(temporary_directory) / "manifest.json"
            await asyncio.to_thread(archive_path.write_bytes, result.archive_bytes)
            await asyncio.to_thread(manifest_path.write_bytes, result.manifest_bytes)
            await _store_with_fenced_intent(
                session_factory,
                storage,
                job_id=job_id,
                attempt_number=attempt_number,
                stage=stage,
                parent_project_id=parent_project_id,
                intent_id=identity.archive_intent_id,
                storage_key=identity.archive_storage_key,
                source_path=archive_path,
                expected_size=len(result.archive_bytes),
                expected_sha256=result.archive_sha256,
            )
            await _store_with_fenced_intent(
                session_factory,
                storage,
                job_id=job_id,
                attempt_number=attempt_number,
                stage=stage,
                parent_project_id=parent_project_id,
                intent_id=identity.manifest_intent_id,
                storage_key=identity.manifest_storage_key,
                source_path=manifest_path,
                expected_size=len(result.manifest_bytes),
                expected_sha256=result.manifest_sha256,
            )
        async with session_factory() as session:
            return await finalize_generated_project_revision(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                revision_id=identity.revision_id,
                archive_write_intent_id=identity.archive_intent_id,
                manifest_write_intent_id=identity.manifest_intent_id,
                storage_backend=settings.storage_backend,
                archive_storage_key=identity.archive_storage_key,
                manifest_storage_key=identity.manifest_storage_key,
                archive_sha256=result.archive_sha256,
                archive_size_bytes=len(result.archive_bytes),
                file_manifest=result.manifest,
                file_manifest_sha256=result.manifest_sha256,
                manifest_size_bytes=len(result.manifest_bytes),
                generator_version=result.generator_version,
                outcome=(
                    ReconstructionOutcome.PARTIAL
                    if result.manifest["limitations"]
                    else ReconstructionOutcome.SUCCESS
                ),
                limitation_codes=result.manifest["limitations"],
                repair=repair,
            )
    except Exception as error:
        cleanup_failed = False
        for intent in reserved_intents or ():
            try:
                await _cleanup_unpublished_intent(session_factory, storage, intent)
            except Exception:
                cleanup_failed = True
        if cleanup_failed:
            raise GeneratedStorageCleanupPendingError(error) from error
        raise


async def generate_reconstruction_project(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: UUID,
    *,
    settings: Settings | None = None,
    max_attempts: int = 3,
    processing_claim: ProcessingClaim | None = None,
) -> GeneratedProjectRevision:
    """Run the deterministic generation checkpoint and publish its verified archive."""

    effective_settings = settings or get_settings()
    async with session_factory() as session:
        checkpoint = await begin_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.GENERATION,
            max_attempts=max_attempts,
        )
    if checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED:
        checkpoint_data = checkpoint.checkpoint_data or {}
        try:
            revision_id = UUID(str(checkpoint_data["revision_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "The completed generation checkpoint is missing its revision identity."
            ) from error
        storage = create_storage_backend_for(effective_settings.storage_backend, effective_settings)
        return await _verify_published_revision(session_factory, storage, revision_id)

    if processing_claim is not None:
        if (
            processing_claim.operation_type != "reconstruction_generation"
            or processing_claim.reconstruction_job_id != job_id
            or processing_claim.project_id is None
            or processing_claim.file_asset_id is not None
        ):
            raise ReconstructionGenerationArtifactError(
                "Generation received a processing claim for another operation."
            )
        async with session_factory() as session:
            checkpoint = await bind_reconstruction_generation_processing_claim(
                session,
                job_id=job_id,
                operation_id=processing_claim.operation_id,
                lease_generation=processing_claim.lease_generation,
                lease_owner=processing_claim.lease_owner,
            )

    attempt_number = checkpoint.attempt_count
    running_checkpoint_data = checkpoint.checkpoint_data
    if not isinstance(running_checkpoint_data, dict):
        raise ReconstructionGenerationArtifactError("Generation checkpoint lineage is missing.")
    try:
        parent_project_id = UUID(str(running_checkpoint_data["parent_project_id"]))
        report_id = UUID(str(running_checkpoint_data["analysis_report_id"]))
        plan_id = UUID(str(running_checkpoint_data["reconstruction_plan_id"]))
    except (KeyError, TypeError, ValueError) as error:
        raise ReconstructionGenerationArtifactError(
            "Generation checkpoint lineage is malformed."
        ) from error

    storage = create_storage_backend_for(effective_settings.storage_backend, effective_settings)
    identity = _storage_identity(job_id, attempt_number)
    try:
        await _cleanup_old_unpublished_intents(
            session_factory,
            storage,
            _CleanupFence(job_id, ReconstructionStage.GENERATION, attempt_number),
            {identity.archive_storage_key, identity.manifest_storage_key},
        )
        async with session_factory() as session:
            inventory = await coordinate_reconstruction_inventory(
                session,
                job_id,
                settings=effective_settings,
                include_source_contents=True,
            )
        async with session_factory() as session:
            job = await session.get(ReconstructionJob, job_id)
            if job is None:
                raise ReconstructionGenerationArtifactError("Reconstruction job not found.")
            report = await get_analysis_report_revision(
                session,
                job_id=job_id,
                report_id=report_id,
                content_sha256=str(running_checkpoint_data["analysis_report_sha256"]),
            )
            plan = await get_reconstruction_plan_revision(
                session,
                job_id=job_id,
                plan_id=plan_id,
            )
            lineage = _lineage_from_records(job, parent_project_id, report, plan)
            result = build_generated_project_from_inventory(
                inventory,
                lineage,
                report.payload,
                plan.payload,
            )
        _require_publishable(result, effective_settings)
        return await _publish_build(
            session_factory,
            storage,
            effective_settings,
            result,
            identity,
            job_id=job_id,
            attempt_number=attempt_number,
            parent_project_id=parent_project_id,
        )
    except Exception as error:
        await _record_generation_failure(
            session_factory,
            job_id=job_id,
            attempt_number=attempt_number,
            error=(
                error.publication_error
                if isinstance(error, GeneratedStorageCleanupPendingError)
                else error
            ),
        )
        raise


async def publish_repaired_project(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt_number: int,
    settings: Settings,
    repair: GeneratedProjectRepair,
    framed_pages: frozenset[str],
    replaced_files: Mapping[str, bytes],
    repairs: Sequence[Mapping[str, object]],
) -> GeneratedProjectRevision:
    """Rebuild the project from its pinned source with a repair, and publish the next revision."""

    async with session_factory() as session:
        inventory = await coordinate_reconstruction_inventory(
            session, job_id, settings=settings, include_source_contents=True
        )
    async with session_factory() as session:
        job = await session.get(ReconstructionJob, job_id)
        source = await session.get(GeneratedProjectRevision, repair.source_revision_id)
        if job is None or source is None or source.reconstruction_job_id != job_id:
            raise ReconstructionGenerationArtifactError("The repaired revision does not exist.")
        report = await get_analysis_report_revision(
            session,
            job_id=job_id,
            report_id=source.analysis_report_id,
            content_sha256=source.analysis_report_sha256,
        )
        plan = await get_reconstruction_plan_revision(
            session, job_id=job_id, plan_id=source.reconstruction_plan_id
        )
        result = build_generated_project_from_inventory(
            inventory,
            _lineage_from_records(job, source.parent_project_id, report, plan),
            report.payload,
            plan.payload,
            framed_pages=framed_pages,
            replaced_files=replaced_files,
            repairs=repairs,
        )
    _require_publishable(result, settings)
    storage = create_storage_backend_for(settings.storage_backend, settings)
    # The validation attempt is part of the identity, so a takeover never reuses these objects.
    identity = _storage_identity(
        job_id, attempt_number, f":repair-of-revision-{source.revision_number}"
    )
    await _cleanup_old_unpublished_intents(
        session_factory,
        storage,
        _CleanupFence(job_id, ReconstructionStage.VALIDATION, attempt_number),
        {identity.archive_storage_key, identity.manifest_storage_key},
    )
    return await _publish_build(
        session_factory,
        storage,
        settings,
        result,
        identity,
        job_id=job_id,
        attempt_number=attempt_number,
        parent_project_id=source.parent_project_id,
        repair=repair,
    )
