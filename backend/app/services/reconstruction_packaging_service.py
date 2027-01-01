"""Workflow-owned reproducible packaging for validated generated revisions."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    ReconstructionCheckpointStatus,
    ReconstructionStage,
    StorageWriteIntentState,
)
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionJob,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_storage_quota import ProjectStorageQuotaExceededError
from backend.app.services.reconstruction_generation_service import (
    _cleanup_old_unpublished_intents,
    _cleanup_unpublished_intent,
    _CleanupFence,
    load_generated_project_archive,
)
from backend.app.services.reconstruction_packaging import (
    ReconstructionPackagingError,
    build_output_package,
    verify_output_package_archive,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionGenerationArtifactError,
    ReconstructionStageTransitionError,
    begin_reconstruction_stage,
    bind_reconstruction_packaging_processing_claim,
    fail_reconstruction_job_after_stage,
    fail_reconstruction_stage,
    finalize_output_package,
    reserve_output_package_storage_intent,
    transition_output_package_storage_intent,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend


async def _copy_verified_package(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    package_id: UUID,
    directory: Path,
) -> tuple[OutputPackage, Path]:
    """Copy a published package into the directory and verify the copy."""

    async with session_factory() as session:
        package = await session.get(OutputPackage, package_id)
        if package is None:
            raise ReconstructionGenerationArtifactError("Output package was not found.")
        intent = await session.get(StorageWriteIntent, package.package_write_intent_id)
    if intent is None or intent.state != StorageWriteIntentState.PUBLISHED:
        raise ReconstructionGenerationArtifactError("Output package storage is not published.")
    metadata = await storage.inspect(intent.object_key)
    if (
        metadata.size_bytes != package.package_size_bytes
        or metadata.sha256 != package.package_sha256
    ):
        raise ReconstructionPackagingError("Output package storage integrity check failed.")
    archive_path = directory / "package.zip"
    await storage.copy_to(intent.object_key, archive_path)
    if archive_path.stat().st_size > package.package_size_bytes:
        raise ReconstructionPackagingError("Output package storage exceeds its immutable size.")
    canonical_manifest = json.dumps(
        package.package_manifest,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    if (
        len(canonical_manifest) != package.package_manifest_size_bytes
        or hashlib.sha256(canonical_manifest).hexdigest() != package.package_manifest_sha256
    ):
        raise ReconstructionPackagingError("Output package manifest integrity check failed.")
    await asyncio.to_thread(verify_output_package_archive, archive_path, package.package_manifest)
    return package, archive_path


async def _load_verified_package(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    package_id: UUID,
) -> tuple[OutputPackage, bytes]:
    with TemporaryDirectory(prefix="forgestruct-package-verify-") as temporary_directory:
        package, archive_path = await _copy_verified_package(
            session_factory, storage, package_id, Path(temporary_directory)
        )
        return package, await asyncio.to_thread(archive_path.read_bytes)


async def load_output_package_archive(
    session_factory: async_sessionmaker[AsyncSession],
    package_id: UUID,
    *,
    settings: Settings | None = None,
) -> tuple[OutputPackage, bytes]:
    effective_settings = settings or get_settings()
    storage = create_storage_backend_for(effective_settings.storage_backend, effective_settings)
    return await _load_verified_package(session_factory, storage, package_id)


async def copy_output_package_archive(
    session_factory: async_sessionmaker[AsyncSession],
    package_id: UUID,
    directory: Path,
    *,
    settings: Settings,
) -> tuple[OutputPackage, Path]:
    """Copy a published package with the same checks, without holding it in memory."""

    storage = create_storage_backend_for(settings.storage_backend, settings)
    return await _copy_verified_package(session_factory, storage, package_id, directory)


async def _record_package_failure(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt_number: int,
    error: Exception,
) -> None:
    async with session_factory() as session:
        try:
            checkpoint = await fail_reconstruction_stage(
                session,
                job_id=job_id,
                stage=ReconstructionStage.PACKAGING,
                attempt_number=attempt_number,
                error_code=(
                    "PROJECT_STORAGE_QUOTA_EXCEEDED"
                    if isinstance(error, ProjectStorageQuotaExceededError)
                    else (
                        "OUTPUT_PACKAGE_INPUT_INVALID"
                        if isinstance(error, ReconstructionPackagingError)
                        else "OUTPUT_PACKAGE_FAILED"
                    )
                ),
                error="Output package creation failed; no package was published.",
            )
            if (
                isinstance(
                    error,
                    (ProjectStorageQuotaExceededError, ReconstructionPackagingError),
                )
                or checkpoint.attempt_count >= checkpoint.max_attempts
            ):
                await fail_reconstruction_job_after_stage(
                    session,
                    job_id=job_id,
                    stage=ReconstructionStage.PACKAGING,
                    attempt_number=attempt_number,
                    permanent=True,
                )
        except ReconstructionStageTransitionError:
            return


async def create_reconstruction_output_package(
    session_factory: async_sessionmaker[AsyncSession],
    claim: ProcessingClaim,
    *,
    settings: Settings | None = None,
    max_attempts: int = 3,
) -> OutputPackage:
    """Publish a separate package only after every mandatory generated gate passes."""

    if (
        claim.operation_type != "reconstruction_packaging"
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
    ):
        raise ValueError("Output packaging requires a job-owned packaging operation.")
    job_id = claim.reconstruction_job_id
    assert job_id is not None
    effective_settings = settings or get_settings()
    async with session_factory() as session, session.begin():
        job = await session.get(ReconstructionJob, job_id)
        if job is not None and job.status.value == "succeeded":
            existing = await session.scalar(
                select(OutputPackage).where(OutputPackage.reconstruction_job_id == job_id)
            )
            package_id = existing.id if existing is not None else None
        else:
            package_id = None
    storage = create_storage_backend_for(effective_settings.storage_backend, effective_settings)
    if package_id is not None:
        package, _archive = await _load_verified_package(session_factory, storage, package_id)
        return package

    async with session_factory() as session:
        checkpoint = await begin_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.PACKAGING,
            max_attempts=max_attempts,
        )
    if checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED:
        checkpoint_data = checkpoint.checkpoint_data or {}
        try:
            package_id = UUID(str(checkpoint_data["package_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Completed packaging checkpoint has no immutable package ID."
            ) from error
        package, _archive = await _load_verified_package(session_factory, storage, package_id)
        return package
    async with session_factory() as session:
        checkpoint = await bind_reconstruction_packaging_processing_claim(
            session,
            job_id=job_id,
            operation_id=claim.operation_id,
            lease_generation=claim.lease_generation,
            lease_owner=claim.lease_owner,
        )
    attempt_number = checkpoint.attempt_count
    running_checkpoint_data = checkpoint.checkpoint_data
    if not isinstance(running_checkpoint_data, dict):
        raise ReconstructionGenerationArtifactError("Packaging checkpoint lineage is missing.")
    try:
        parent_project_id = UUID(str(running_checkpoint_data["parent_project_id"]))
        revision_id = UUID(str(running_checkpoint_data["generated_revision_id"]))
        package_id = UUID(str(running_checkpoint_data["output_package_id"]))
    except (KeyError, TypeError, ValueError) as error:
        raise ReconstructionGenerationArtifactError(
            "Packaging checkpoint lineage is malformed."
        ) from error
    intent_id = uuid5(package_id, "package-write-intent")
    storage_key = str(uuid5(package_id, "package-object"))
    reserved_intent: StorageWriteIntent | None = None
    try:
        await _cleanup_old_unpublished_intents(
            session_factory,
            storage,
            _CleanupFence(job_id, ReconstructionStage.PACKAGING, attempt_number),
            {storage_key},
        )
        async with session_factory() as session:
            revision = await session.get(GeneratedProjectRevision, revision_id)
            validation_results = list(
                (
                    await session.scalars(
                        select(GeneratedProjectValidationResult)
                        .where(
                            GeneratedProjectValidationResult.id.in_(
                                [
                                    UUID(str(value))
                                    for value in running_checkpoint_data["validation_result_ids"]
                                ]
                            )
                        )
                        .order_by(GeneratedProjectValidationResult.profile)
                    )
                ).all()
            )
        if revision is None:
            raise ReconstructionGenerationArtifactError(
                "Generated revision was removed before packaging."
            )
        _verified_revision, generated_archive = await load_generated_project_archive(
            session_factory,
            revision_id,
            settings=effective_settings,
        )
        package_build = build_output_package(revision, generated_archive, validation_results)
        async with session_factory() as session:
            reserved_intent = await reserve_output_package_storage_intent(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                package_id=package_id,
                parent_project_id=parent_project_id,
                storage_backend=effective_settings.storage_backend,
                intent_id=intent_id,
                storage_key=storage_key,
                size_bytes=len(package_build.archive_bytes),
                quota_bytes=effective_settings.storage_project_quota_bytes,
                total_quota_bytes=effective_settings.storage_total_quota_bytes,
            )
        with TemporaryDirectory(prefix="forgestruct-package-") as temporary_directory:
            package_path = Path(temporary_directory) / "output-package.zip"
            await asyncio.to_thread(package_path.write_bytes, package_build.archive_bytes)

            async def before_write() -> None:
                async with session_factory() as session:
                    await transition_output_package_storage_intent(
                        session,
                        job_id=job_id,
                        attempt_number=attempt_number,
                        parent_project_id=parent_project_id,
                        intent_id=intent_id,
                        state=StorageWriteIntentState.WRITING,
                    )

            async def after_write() -> None:
                async with session_factory() as session:
                    await transition_output_package_storage_intent(
                        session,
                        job_id=job_id,
                        attempt_number=attempt_number,
                        parent_project_id=parent_project_id,
                        intent_id=intent_id,
                        state=StorageWriteIntentState.PUBLISHED,
                    )

            metadata = await storage.store_with_intent(
                package_path,
                storage_key,
                before_write=before_write,
                after_write=after_write,
            )
        if (
            metadata.size_bytes != len(package_build.archive_bytes)
            or metadata.sha256 != package_build.archive_sha256
        ):
            raise ReconstructionPackagingError(
                "Stored package bytes failed integrity verification."
            )
        async with session_factory() as session:
            package = await finalize_output_package(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                package_id=package_id,
                package_write_intent_id=intent_id,
                storage_backend=effective_settings.storage_backend,
                package_storage_key=storage_key,
                package_manifest=package_build.package_manifest,
                package_manifest_sha256=package_build.package_manifest_sha256,
                package_manifest_size_bytes=len(package_build.package_manifest_bytes),
                package_sha256=package_build.archive_sha256,
                package_size_bytes=len(package_build.archive_bytes),
                package_version=package_build.package_version,
                outcome=package_build.outcome,
                limitation_codes=package_build.package_manifest["limitations"],
            )
        return package
    except Exception as error:
        if reserved_intent is not None:
            with suppress(Exception):
                await _cleanup_unpublished_intent(session_factory, storage, reserved_intent)
        await _record_package_failure(
            session_factory,
            job_id=job_id,
            attempt_number=attempt_number,
            error=error,
        )
        raise
