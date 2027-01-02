from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import get_settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionRepairStatus,
    ReconstructionStage,
    ReconstructionStrategy,
    SecurityAuditAction,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionPlan,
    ReconstructionProject,
    ReconstructionRepairAttempt,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_storage_quota import ensure_project_storage_capacity
from backend.app.services.reconstruction_artifact_hashing import (
    DEFAULT_CANONICALIZATION_VERSION,
    DEFAULT_PAYLOAD_SCHEMA_VERSION,
    canonical_artifact_sha256,
)
from backend.app.services.reconstruction_planning import build_reconstruction_plan
from backend.app.validation.contracts import (
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from backend.app.validation.policy import (
    ValidationLimits,
    sanitize_diagnostic,
    sanitize_diagnostics,
)

_ROLE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
_DRIVE_PREFIX_PATTERN = re.compile(r"[A-Za-z]:")
_OUTPUT_PACKAGE_VERSION = "m12.6-package-v1"
_STAGE_ORDER = (
    ReconstructionStage.CLASSIFICATION,
    ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    ReconstructionStage.PLANNING,
    ReconstructionStage.GENERATION,
    ReconstructionStage.VALIDATION,
    ReconstructionStage.REPAIR,
    ReconstructionStage.PACKAGING,
)
_ANALYSIS_STAGES = frozenset(_STAGE_ORDER[:4])
_GENERATED_VALIDATION_PROFILES = frozenset(
    {
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    }
)


class ReconstructionWorkflowError(Exception):
    """Base error for reconstruction workflow persistence operations."""


class ReconstructionProjectNotFoundError(ReconstructionWorkflowError):
    """The ForgeStruct project or reconstruction session does not exist."""


class ReconstructionProjectNotAvailableError(ReconstructionWorkflowError):
    """The parent ForgeStruct project is archived and cannot accept a run."""


class ReconstructionSourceAssetNotFoundError(ReconstructionWorkflowError):
    """A selected asset is missing or does not belong to the parent project."""


class ReconstructionSourceAssetUnavailableError(ReconstructionWorkflowError):
    """A selected asset is not an available, hash-identified registered source."""


class ReconstructionJobNotFoundError(ReconstructionWorkflowError):
    """The requested reconstruction job does not exist."""


class ReconstructionJobTransitionError(ReconstructionWorkflowError):
    """A requested operational-status or business-outcome transition is invalid."""


class ReconstructionStageTransitionError(ReconstructionWorkflowError):
    """A requested stage checkpoint transition is invalid."""


class ReconstructionAnalysisRecoveryExhaustedError(ReconstructionWorkflowError):
    """A running analysis checkpoint has no recovery attempts remaining."""


class ReconstructionAnalysisArtifactError(ReconstructionWorkflowError):
    """Analysis-only completion is missing consistent report/plan evidence."""


class ReconstructionValidationExecutionError(ReconstructionWorkflowError):
    """An isolated validation attempt returned a sanitized non-success outcome."""


class ReconstructionGenerationArtifactError(ReconstructionWorkflowError):
    """A generated revision cannot be linked to the active pinned workflow attempt."""


@dataclass(frozen=True, slots=True)
class ReconstructionSourceSpec:
    file_asset_id: UUID
    source_path: str
    role: str


def normalize_source_path(path: str) -> str:
    """Validate a source-set path label without materializing or extracting it."""
    if not isinstance(path, str):
        raise ValueError("Source paths must be strings.")
    normalized = path.strip()
    if (
        not normalized
        or len(normalized) > 1024
        or normalized.startswith("/")
        or "\\" in normalized
        or _DRIVE_PREFIX_PATTERN.match(normalized) is not None
        or any(ord(char) < 32 or ord(char) == 127 for char in normalized)
    ):
        raise ValueError("Source paths must be normalized relative POSIX paths.")
    if any(segment in {"", ".", ".."} for segment in normalized.split("/")):
        raise ValueError("Source paths cannot contain empty, dot, or traversal segments.")
    return normalized


def normalize_source_role(role: str) -> str:
    if not isinstance(role, str):
        raise ValueError("Source roles must be strings.")
    normalized = role.strip().lower()
    if not _ROLE_PATTERN.fullmatch(normalized):
        raise ValueError("Source roles must be short lowercase identifiers.")
    return normalized


def reconstruction_source_manifest_sha256(
    entries: Sequence[Mapping[str, str | int]],
) -> str:
    """Hash source manifest entries using the canonical admission serialization."""

    ordered_entries = sorted(
        entries,
        key=lambda entry: (str(entry["source_path"]).casefold(), str(entry["file_asset_id"])),
    )
    manifest = json.dumps(
        ordered_entries, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def _ensure_inactive_transaction(session: AsyncSession, operation: str) -> None:
    if session.in_transaction():
        raise RuntimeError(f"{operation} requires an inactive session transaction.")


def _checkpoint_input_data(checkpoint_data: object) -> object:
    if not isinstance(checkpoint_data, dict):
        return checkpoint_data
    return {key: value for key, value in checkpoint_data.items() if key != "processing_claim"}


async def create_reconstruction_project(
    session: AsyncSession,
    *,
    project_id: UUID,
    created_by_user_id: UUID,
    display_name: str,
) -> ReconstructionProject:
    _ensure_inactive_transaction(session, "Reconstruction session creation")
    normalized_name = display_name.strip()
    if not normalized_name or len(normalized_name) > 150:
        raise ValueError("Reconstruction session names must contain 1 to 150 characters.")
    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None:
            raise ReconstructionProjectNotFoundError("Project not found.")
        if project.status != ProjectStatus.ACTIVE:
            raise ReconstructionProjectNotAvailableError("Archived projects cannot start runs.")
        record = ReconstructionProject(
            project_id=project_id,
            created_by_user_id=created_by_user_id,
            display_name=normalized_name,
        )
        session.add(record)
        await session.flush()
    return record


async def admit_reconstruction_job(
    session: AsyncSession,
    *,
    project_id: UUID,
    reconstruction_project_id: UUID,
    strategy: ReconstructionStrategy,
    reconstruction_mode: ReconstructionMode,
    sources: Sequence[ReconstructionSourceSpec],
    ai_repair_allowed_by: UUID | None = None,
) -> ReconstructionJob:
    """Persist a queued parent job and its immutable source-set manifest atomically."""
    _ensure_inactive_transaction(session, "Reconstruction job admission")
    if not sources:
        raise ValueError("A reconstruction job requires at least one source asset.")
    normalized_sources: list[ReconstructionSourceSpec] = []
    seen_asset_ids: set[UUID] = set()
    seen_paths: set[str] = set()
    for source in sources:
        if source.file_asset_id in seen_asset_ids:
            raise ValueError("A source asset may appear only once in the manifest.")
        path = normalize_source_path(source.source_path)
        role = normalize_source_role(source.role)
        if path.casefold() in seen_paths:
            raise ValueError("Source paths must be unique after normalization.")
        seen_asset_ids.add(source.file_asset_id)
        seen_paths.add(path.casefold())
        normalized_sources.append(ReconstructionSourceSpec(source.file_asset_id, path, role))

    async with session.begin():
        reconstruction_project = await session.scalar(
            select(ReconstructionProject)
            .where(
                ReconstructionProject.id == reconstruction_project_id,
                ReconstructionProject.project_id == project_id,
            )
            .with_for_update()
        )
        if reconstruction_project is None:
            raise ReconstructionProjectNotFoundError("Reconstruction session not found.")
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None:
            raise ReconstructionProjectNotFoundError("Project not found.")
        if project.status != ProjectStatus.ACTIVE:
            raise ReconstructionProjectNotAvailableError("Archived projects cannot start runs.")
        requested = [source.file_asset_id for source in normalized_sources]
        assets = (
            await session.scalars(
                select(FileAsset).where(FileAsset.id.in_(requested)).with_for_update()
            )
        ).all()
        asset_by_id = {asset.id: asset for asset in assets}
        if len(asset_by_id) != len(requested):
            raise ReconstructionSourceAssetNotFoundError("A source asset was not found.")
        entries: list[dict[str, str | int]] = []
        for source in normalized_sources:
            asset = asset_by_id[source.file_asset_id]
            if asset.project_id != project_id:
                raise ReconstructionSourceAssetNotFoundError("A source asset was not found.")
            if (
                asset.status != FileAssetStatus.AVAILABLE
                or asset.original_filename is None
                or asset.sha256 is None
            ):
                raise ReconstructionSourceAssetUnavailableError(
                    "Every source must be an available registered asset with a recorded hash."
                )
            entries.append(
                {
                    "file_asset_id": str(asset.id),
                    "source_path": source.source_path,
                    "role": source.role,
                    "source_filename": asset.original_filename,
                    "source_sha256": asset.sha256,
                    "source_size_bytes": asset.size_bytes,
                }
            )
        job = ReconstructionJob(
            reconstruction_project_id=reconstruction_project_id,
            strategy=strategy,
            reconstruction_mode=reconstruction_mode,
            status=ReconstructionJobStatus.QUEUED,
            outcome=None,
            source_count=len(entries),
            manifest_sha256=reconstruction_source_manifest_sha256(entries),
            ai_repair_enabled=ai_repair_allowed_by is not None,
        )
        session.add(job)
        if ai_repair_allowed_by is not None:
            # Imported here because it loads the server settings, which generation does not need.
            from backend.app.services.security_audit import record_user_action

            # This choice lets content derived from the files leave the platform.
            record_user_action(
                session,
                SecurityAuditAction.RECONSTRUCTION_AI_REPAIR_ALLOWED,
                actor_user_id=ai_repair_allowed_by,
                project_id=project_id,
            )
        await session.flush()
        session.add_all(
            [
                ReconstructionJobSource(
                    reconstruction_job_id=job.id,
                    file_asset_id=UUID(str(entry["file_asset_id"])),
                    source_path=str(entry["source_path"]),
                    role=str(entry["role"]),
                    source_filename=str(entry["source_filename"]),
                    source_sha256=str(entry["source_sha256"]),
                    source_size_bytes=int(entry["source_size_bytes"]),
                )
                for entry in entries
            ]
        )
        session.add(
            ProcessingOperation(
                project_id=project_id,
                reconstruction_job_id=job.id,
                file_asset_id=None,
                operation_type=ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                operation_key=f"reconstruction-analysis-v1:{job.id}",
                status=ProcessingOperationStatus.PENDING,
            )
        )
        await session.flush()
    return job


async def retry_reconstruction_job(
    session: AsyncSession, job_id: UUID, *, requested_by: UUID
) -> ReconstructionJob:
    """Queue a new job with the inputs of one that ended badly, which keeps its own record."""

    _ensure_inactive_transaction(session, "Reconstruction job retry")
    async with session.begin():
        job = await session.get(ReconstructionJob, job_id)
        if job is None:
            raise ReconstructionJobNotFoundError("Reconstruction job not found.")
        if job.status not in {ReconstructionJobStatus.FAILED, ReconstructionJobStatus.CANCELED}:
            raise ReconstructionJobTransitionError("Only failed or canceled jobs can be retried.")
        parent_id, strategy, mode = (
            job.reconstruction_project_id,
            job.strategy,
            job.reconstruction_mode,
        )
        ai_repair_allowed_by = requested_by if job.ai_repair_enabled else None
        project_id = await session.scalar(
            select(ReconstructionProject.project_id).where(ReconstructionProject.id == parent_id)
        )
        sources = [
            ReconstructionSourceSpec(source.file_asset_id, source.source_path, source.role)
            for source in await session.scalars(
                select(ReconstructionJobSource)
                .where(ReconstructionJobSource.reconstruction_job_id == job_id)
                .order_by(ReconstructionJobSource.source_path)
            )
        ]
    if project_id is None:
        raise ReconstructionProjectNotFoundError("Project not found.")
    return await admit_reconstruction_job(
        session,
        project_id=project_id,
        reconstruction_project_id=parent_id,
        strategy=strategy,
        reconstruction_mode=mode,
        sources=sources,
        ai_repair_allowed_by=ai_repair_allowed_by,
    )


async def _locked_job(session: AsyncSession, job_id: UUID) -> ReconstructionJob:
    job = await session.scalar(
        select(ReconstructionJob)
        .where(ReconstructionJob.id == job_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if job is None:
        raise ReconstructionJobNotFoundError("Reconstruction job not found.")
    return job


async def start_reconstruction_job(session: AsyncSession, job_id: UUID) -> ReconstructionJob:
    _ensure_inactive_transaction(session, "Reconstruction job start")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status != ReconstructionJobStatus.QUEUED:
            raise ReconstructionJobTransitionError("Only queued jobs can be started.")
        job.status = ReconstructionJobStatus.RUNNING
    return job


async def _checkpoint(
    session: AsyncSession, job_id: UUID, stage: ReconstructionStage
) -> ReconstructionStageCheckpoint | None:
    return await session.scalar(
        select(ReconstructionStageCheckpoint)
        .where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == stage,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )


async def _generation_processing_claim_is_current(
    session: AsyncSession,
    job_id: UUID,
    checkpoint: ReconstructionStageCheckpoint,
    operation_type: ProcessingOperationType = ProcessingOperationType.RECONSTRUCTION_GENERATION,
) -> bool:
    checkpoint_data = checkpoint.checkpoint_data
    if not isinstance(checkpoint_data, dict):
        return operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS
    if "processing_claim" in checkpoint_data:
        claim_data = checkpoint_data["processing_claim"]
        if not isinstance(claim_data, dict):
            return False
        checkpoint_data = claim_data
    elif operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS:
        return True
    operation_id_value = checkpoint_data.get("processing_operation_id")
    parent_project_id_value = checkpoint_data.get("parent_project_id")
    lease_owner = checkpoint_data.get("processing_lease_owner")
    lease_generation = checkpoint_data.get("processing_lease_generation")
    stage_attempt = checkpoint_data.get("processing_stage_attempt_number")
    if all(
        value is None
        for value in (
            operation_id_value,
            lease_owner,
            lease_generation,
            stage_attempt,
        )
    ):
        return True
    if (
        not isinstance(operation_id_value, str)
        or not isinstance(parent_project_id_value, str)
        or not isinstance(lease_owner, str)
        or not isinstance(lease_generation, int)
        or stage_attempt != checkpoint.attempt_count
    ):
        return False
    try:
        operation_id = UUID(operation_id_value)
        parent_project_id = UUID(parent_project_id_value)
    except ValueError:
        return False
    current_operation_id = await session.scalar(
        select(ProcessingOperation.id)
        .where(
            ProcessingOperation.id == operation_id,
            ProcessingOperation.reconstruction_job_id == job_id,
            ProcessingOperation.project_id == parent_project_id,
            ProcessingOperation.operation_type == operation_type,
            ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
            ProcessingOperation.lease_generation == lease_generation,
            ProcessingOperation.lease_owner == lease_owner,
            ProcessingOperation.lease_expires_at > func.clock_timestamp(),
        )
        .with_for_update()
    )
    return current_operation_id is not None


_STAGE_OPERATIONS = {
    ReconstructionStage.GENERATION: ProcessingOperationType.RECONSTRUCTION_GENERATION,
    ReconstructionStage.VALIDATION: ProcessingOperationType.RECONSTRUCTION_VALIDATION,
    ReconstructionStage.PACKAGING: ProcessingOperationType.RECONSTRUCTION_PACKAGING,
}


_DECIDED_REPAIR_STATUSES = frozenset(
    {ReconstructionCheckpointStatus.SKIPPED, ReconstructionCheckpointStatus.SUCCEEDED}
)
# The limit covers both kinds of repair and holds across recoveries of the same job.
MAX_REPAIR_ATTEMPTS = 3
AI_REPAIR_REASON_PREFIX = "ai_"
_MAX_RECORDED_FINDINGS = 20


@dataclass(frozen=True, slots=True)
class GeneratedProjectRepair:
    """Why a revision is repaired, and which failed revision the repair starts from."""

    source_revision_id: UUID
    reason_code: str
    triggering_findings: tuple[str, ...]


async def _latest_generated_revision(
    session: AsyncSession, job_id: UUID
) -> GeneratedProjectRevision | None:
    return await session.scalar(
        select(GeneratedProjectRevision)
        .where(GeneratedProjectRevision.reconstruction_job_id == job_id)
        .order_by(GeneratedProjectRevision.revision_number.desc())
        .limit(1)
    )


async def _next_repair_attempt_number(session: AsyncSession, job_id: UUID) -> int:
    latest = await session.scalar(
        select(func.max(ReconstructionRepairAttempt.attempt_number)).where(
            ReconstructionRepairAttempt.reconstruction_job_id == job_id
        )
    )
    return int(latest or 0) + 1


def _repair_record(
    *,
    job_id: UUID,
    parent_project_id: UUID,
    number: int,
    status: ReconstructionRepairStatus,
    repair: GeneratedProjectRepair,
    resulting_revision_id: UUID | None = None,
) -> ReconstructionRepairAttempt:
    return ReconstructionRepairAttempt(
        parent_project_id=parent_project_id,
        reconstruction_job_id=job_id,
        attempt_number=number,
        source_revision_id=repair.source_revision_id,
        resulting_revision_id=resulting_revision_id,
        status=status,
        reason_code=repair.reason_code,
        triggering_findings=list(repair.triggering_findings[:_MAX_RECORDED_FINDINGS]),
    )


async def record_failed_reconstruction_repair(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    repair: GeneratedProjectRepair,
) -> None:
    """Record a repair that changed nothing, so that it still counts against the limit."""

    _ensure_inactive_transaction(session, "Reconstruction repair failure")
    async with session.begin():
        await require_current_reconstruction_attempt(
            session,
            job_id=job_id,
            stage=ReconstructionStage.VALIDATION,
            attempt_number=attempt_number,
        )
        source = await session.get(GeneratedProjectRevision, repair.source_revision_id)
        if source is None or source.reconstruction_job_id != job_id:
            raise ReconstructionGenerationArtifactError("The repaired revision does not exist.")
        session.add(
            _repair_record(
                job_id=job_id,
                parent_project_id=source.parent_project_id,
                number=await _next_repair_attempt_number(session, job_id),
                status=ReconstructionRepairStatus.FAILED,
                repair=repair,
            )
        )


async def require_current_reconstruction_attempt(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    attempt_number: int,
) -> None:
    """Lock the job and prove that this attempt still owns its publishing stage.

    The caller's transaction keeps the locks, so no newer attempt can take over before it commits.
    That covers database changes in the same transaction and nothing that happens after it.
    """

    job = await _locked_job(session, job_id)
    checkpoint = await _checkpoint(session, job_id, stage)
    if (
        job.status != ReconstructionJobStatus.RUNNING
        or job.current_stage != stage
        or checkpoint is None
        or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        or checkpoint.attempt_count != attempt_number
        or not await _generation_processing_claim_is_current(
            session, job_id, checkpoint, _STAGE_OPERATIONS[stage]
        )
    ):
        raise ReconstructionStageTransitionError(
            "This worker no longer owns the reconstruction stage."
        )


async def _require_current_stage_lease(
    session: AsyncSession,
    job_id: UUID,
    stage: ReconstructionStage,
    checkpoint: ReconstructionStageCheckpoint,
) -> None:
    """Refuse a failure record from a worker whose lease expired or was taken over.

    The attempt number is not enough: a newer worker owns the operation from its claim, but the
    attempt number advances only when that worker first binds the stage.
    """

    operation_type = _STAGE_OPERATIONS.get(stage)
    if operation_type is not None and not await _generation_processing_claim_is_current(
        session, job_id, checkpoint, operation_type
    ):
        raise ReconstructionStageTransitionError("The stage processing lease is stale.")


async def bind_reconstruction_analysis_processing_claim(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    claim: ProcessingClaim,
) -> ReconstructionStageCheckpoint:
    """Bind an analysis stage to the active durable processing lease."""

    _ensure_inactive_transaction(session, "Analysis processing-claim binding")
    if (
        stage not in _ANALYSIS_STAGES
        or claim.operation_type != ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id != job_id
    ):
        raise ReconstructionStageTransitionError(
            "An analysis checkpoint requires a matching analysis processing claim."
        )
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        parent_project_id = await session.scalar(
            select(ReconstructionProject.project_id).where(
                ReconstructionProject.id == job.reconstruction_project_id
            )
        )
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.project_id == parent_project_id,
                ProcessingOperation.reconstruction_job_id == job_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or operation is None
        ):
            raise ReconstructionStageTransitionError(
                "The analysis checkpoint or processing claim is no longer active."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if checkpoint_data is None:
            checkpoint_data = {}
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionAnalysisArtifactError(
                "The analysis checkpoint claim metadata is malformed."
            )
        claim_data = checkpoint_data.get("processing_claim", {})
        if not isinstance(claim_data, dict):
            raise ReconstructionAnalysisArtifactError(
                "The analysis checkpoint claim metadata is malformed."
            )
        prior_stage_attempt = claim_data.get("processing_stage_attempt_number")
        prior_lease_generation = claim_data.get("processing_lease_generation")
        prior_operation_id = claim_data.get("processing_operation_id")
        if prior_stage_attempt is not None:
            if (
                not isinstance(prior_stage_attempt, int)
                or not isinstance(prior_lease_generation, int)
                or not isinstance(prior_operation_id, str)
                or prior_operation_id != str(claim.operation_id)
                or prior_stage_attempt > checkpoint.attempt_count
                or claim.lease_generation < prior_lease_generation
            ):
                raise ReconstructionStageTransitionError(
                    "A stale analysis processing claim cannot take checkpoint ownership."
                )
            if (
                prior_stage_attempt == checkpoint.attempt_count
                and claim.lease_generation > prior_lease_generation
            ):
                if checkpoint.attempt_count >= checkpoint.max_attempts:
                    raise ReconstructionStageTransitionError(
                        "Analysis exhausted its checkpoint attempt limit during recovery."
                    )
                checkpoint.attempt_count += 1
                checkpoint.recovery_count += 1
                checkpoint.started_at = datetime.now(UTC)
                job.recovery_count += 1
        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "processing_claim": {
                "parent_project_id": str(parent_project_id),
                "processing_operation_id": str(claim.operation_id),
                "processing_lease_owner": claim.lease_owner,
                "processing_stage_attempt_number": checkpoint.attempt_count,
                "processing_lease_generation": claim.lease_generation,
            },
        }
        return checkpoint


async def recover_reconstruction_analysis_checkpoint(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> ReconstructionStageCheckpoint | None:
    """Fence an interrupted analysis attempt before a replacement claim resumes it."""

    _ensure_inactive_transaction(session, "Analysis checkpoint recovery")
    if (
        claim.operation_type != ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value
        or claim.project_id is None
        or claim.reconstruction_job_id is None
        or claim.file_asset_id is not None
    ):
        raise ReconstructionStageTransitionError("Invalid reconstruction analysis claim.")
    async with session.begin():
        job = await _locked_job(session, claim.reconstruction_job_id)
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == claim.reconstruction_job_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ReconstructionStageTransitionError(
                "The reconstruction analysis processing claim is stale."
            )
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage not in _ANALYSIS_STAGES
        ):
            return None
        checkpoint = await _checkpoint(session, job.id, job.current_stage)
        if checkpoint is None or checkpoint.status != ReconstructionCheckpointStatus.RUNNING:
            return None
        if checkpoint.attempt_count >= checkpoint.max_attempts:
            raise ReconstructionAnalysisRecoveryExhaustedError(
                "The analysis stage exhausted its attempts before recovery."
            )
        checkpoint.attempt_count += 1
        checkpoint.recovery_count += 1
        checkpoint.started_at = datetime.now(UTC)
        job.recovery_count += 1
        return checkpoint


def _stage_allowed(job: ReconstructionJob, stage: ReconstructionStage) -> bool:
    if stage not in _STAGE_ORDER:
        return False
    return job.reconstruction_mode != ReconstructionMode.ANALYSIS_ONLY or stage in _ANALYSIS_STAGES


async def begin_reconstruction_stage(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    max_attempts: int = 3,
    validation_profile: ValidationProfile | None = None,
    generated_gates: bool = False,
) -> ReconstructionStageCheckpoint:
    _ensure_inactive_transaction(session, "Reconstruction stage start")
    if max_attempts <= 0:
        raise ValueError("Maximum stage attempts must be greater than zero.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status != ReconstructionJobStatus.RUNNING:
            raise ReconstructionStageTransitionError(
                "Stages can run only while the job is running."
            )
        if not _stage_allowed(job, stage):
            raise ReconstructionStageTransitionError(
                "Analysis-only jobs cannot enter generation, validation, repair, or packaging."
            )
        running = await session.scalar(
            select(ReconstructionStageCheckpoint.id).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                ReconstructionStageCheckpoint.status == ReconstructionCheckpointStatus.RUNNING,
            )
        )
        if running is not None and job.current_stage != stage:
            raise ReconstructionStageTransitionError(
                "The current stage must finish before another begins."
            )
        stage_input_data: dict[str, object] | None = None
        if stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS:
            source_report = await session.scalar(
                select(AnalysisReport).where(
                    AnalysisReport.id == job.analysis_report_id,
                    AnalysisReport.reconstruction_job_id == job_id,
                    AnalysisReport.revision == 1,
                )
            )
            if source_report is None or source_report.source_manifest_sha256 != job.manifest_sha256:
                raise ReconstructionStageTransitionError(
                    "Behavior analysis requires the pinned M12.3 source report."
                )
            try:
                await get_analysis_report_revision(
                    session,
                    job_id=job_id,
                    report_id=source_report.id,
                    content_sha256=source_report.content_sha256,
                )
            except ReconstructionAnalysisArtifactError as error:
                raise ReconstructionStageTransitionError(
                    "Behavior analysis requires a valid M12.3 source report."
                ) from error
            stage_input_data = {
                "source_report_id": str(source_report.id),
                "source_report_sha256": source_report.content_sha256,
                "source_manifest_sha256": job.manifest_sha256,
            }
        if stage == ReconstructionStage.PLANNING:
            behavior_checkpoint = await _checkpoint(
                session, job_id, ReconstructionStage.BEHAVIOR_UI_ANALYSIS
            )
            enriched_report = await session.scalar(
                select(AnalysisReport).where(
                    AnalysisReport.id == job.analysis_report_id,
                    AnalysisReport.reconstruction_job_id == job_id,
                )
            )
            if (
                behavior_checkpoint is None
                or behavior_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
                or enriched_report is None
                or enriched_report.revision <= 1
            ):
                raise ReconstructionStageTransitionError(
                    "Planning requires a successfully finalized enriched report."
                )
            try:
                await get_analysis_report_revision(
                    session,
                    job_id=job_id,
                    report_id=enriched_report.id,
                    content_sha256=enriched_report.content_sha256,
                )
            except ReconstructionAnalysisArtifactError as error:
                raise ReconstructionStageTransitionError(
                    "Planning requires a valid enriched report snapshot."
                ) from error
            stage_input_data = {
                "analysis_report_id": str(enriched_report.id),
                "analysis_report_sha256": enriched_report.content_sha256,
                "source_manifest_sha256": job.manifest_sha256,
                "strategy": job.strategy.value,
            }
        elif stage == ReconstructionStage.GENERATION:
            planning_checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PLANNING)
            if (
                planning_checkpoint is None
                or planning_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
                or job.reconstruction_plan_id is None
            ):
                raise ReconstructionStageTransitionError(
                    "Generation requires a successfully finalized reconstruction plan."
                )
            plan = await get_reconstruction_plan_revision(
                session,
                job_id=job_id,
                plan_id=job.reconstruction_plan_id,
            )
            report = await get_analysis_report_revision(
                session,
                job_id=job_id,
                report_id=plan.analysis_report_id,
                content_sha256=plan.analysis_report_sha256,
            )
            if (
                report.revision != plan.analysis_report_revision
                or report.revision <= 1
                or plan.source_manifest_sha256 != job.manifest_sha256
                or plan.strategy != job.strategy
            ):
                raise ReconstructionStageTransitionError(
                    "Generation requires the exact current plan and report lineage."
                )
            parent_project_id = await session.scalar(
                select(ReconstructionProject.project_id).where(
                    ReconstructionProject.id == job.reconstruction_project_id
                )
            )
            parent_project = (
                await session.get(Project, parent_project_id)
                if parent_project_id is not None
                else None
            )
            if parent_project is None or parent_project.status not in {
                ProjectStatus.ACTIVE,
                ProjectStatus.ARCHIVED,
            }:
                raise ReconstructionStageTransitionError(
                    "Generation requires an active parent project."
                )
            stage_input_data = {
                "parent_project_id": str(parent_project.id),
                "source_manifest_sha256": job.manifest_sha256,
                "analysis_report_id": str(report.id),
                "analysis_report_revision": report.revision,
                "analysis_report_sha256": report.content_sha256,
                "reconstruction_plan_id": str(plan.id),
                "reconstruction_plan_revision": plan.revision,
                "reconstruction_plan_sha256": plan.content_sha256,
                "strategy": job.strategy.value,
            }
        elif stage == ReconstructionStage.VALIDATION:
            if generated_gates and validation_profile is not None:
                raise ReconstructionStageTransitionError(
                    "Composite generated validation cannot select an individual profile."
                )
            if not generated_gates and not isinstance(validation_profile, ValidationProfile):
                raise ReconstructionStageTransitionError(
                    "Validation requires a fixed server-defined profile."
                )
            profile_value = (
                validation_profile.value
                if isinstance(validation_profile, ValidationProfile)
                else "mandatory_generated_project_gates"
            )
            if generated_gates or validation_profile in _GENERATED_VALIDATION_PROFILES:
                generation_checkpoint = await _checkpoint(
                    session,
                    job_id,
                    ReconstructionStage.GENERATION,
                )
                if (
                    generation_checkpoint is None
                    or generation_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
                    or not isinstance(generation_checkpoint.checkpoint_data, dict)
                ):
                    raise ReconstructionStageTransitionError(
                        "Generated validation requires a successful generation checkpoint."
                    )
                try:
                    revision_id = UUID(str(generation_checkpoint.checkpoint_data["revision_id"]))
                except (KeyError, TypeError, ValueError) as error:
                    raise ReconstructionStageTransitionError(
                        "Generated validation checkpoint lineage is malformed."
                    ) from error
                generated = await session.get(GeneratedProjectRevision, revision_id)
                # A repair publishes a later revision while this stage runs.
                revision = await _latest_generated_revision(session, job_id)
                parent_project_id = await session.scalar(
                    select(ReconstructionProject.project_id).where(
                        ReconstructionProject.id == job.reconstruction_project_id
                    )
                )
                if (
                    generated is None
                    or revision is None
                    or generated.reconstruction_job_id != job_id
                    or revision.parent_project_id != parent_project_id
                    or revision.source_manifest_sha256 != job.manifest_sha256
                    or generated.archive_sha256
                    != generation_checkpoint.checkpoint_data.get("archive_sha256")
                ):
                    raise ReconstructionStageTransitionError(
                        "Generated validation requires the exact published job revision."
                    )
                stage_input_data = {
                    "parent_project_id": str(parent_project_id),
                    "source_kind": "generated_project",
                    "profile": profile_value,
                    "source_manifest_sha256": job.manifest_sha256,
                    "generated_revision_id": str(revision.id),
                    "generated_revision_number": revision.revision_number,
                    "generated_archive_sha256": revision.archive_sha256,
                }
            else:
                stage_input_data = {
                    "source_kind": "registered_uploads",
                    "profile": profile_value,
                    "source_manifest_sha256": job.manifest_sha256,
                }
        elif stage == ReconstructionStage.PACKAGING:
            generation_checkpoint = await _checkpoint(
                session,
                job_id,
                ReconstructionStage.GENERATION,
            )
            validation_checkpoint = await _checkpoint(
                session,
                job_id,
                ReconstructionStage.VALIDATION,
            )
            repair_checkpoint = await _checkpoint(
                session,
                job_id,
                ReconstructionStage.REPAIR,
            )
            if (
                generation_checkpoint is None
                or generation_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
                or validation_checkpoint is None
                or validation_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
                or repair_checkpoint is None
                or repair_checkpoint.status not in _DECIDED_REPAIR_STATUSES
                or not isinstance(validation_checkpoint.checkpoint_data, dict)
            ):
                raise ReconstructionStageTransitionError(
                    "Packaging requires generated output, mandatory validation, and an explicit "
                    "repair disposition."
                )
            try:
                revision_id = UUID(
                    str(validation_checkpoint.checkpoint_data["generated_revision_id"])
                )
            except (KeyError, TypeError, ValueError) as error:
                raise ReconstructionStageTransitionError(
                    "Packaging checkpoint lineage is malformed."
                ) from error
            revision = await session.get(GeneratedProjectRevision, revision_id)
            validation_results = list(
                (
                    await session.scalars(
                        select(GeneratedProjectValidationResult)
                        .where(
                            GeneratedProjectValidationResult.generated_project_revision_id
                            == revision_id,
                            GeneratedProjectValidationResult.validation_attempt_number
                            == validation_checkpoint.attempt_count,
                        )
                        .order_by(GeneratedProjectValidationResult.profile)
                    )
                ).all()
            )
            required_profiles = {
                ValidationProfile.GENERATED_PROJECT_SECURITY.value,
                ValidationProfile.GENERATED_PROJECT_TYPECHECK.value,
                ValidationProfile.GENERATED_PROJECT_BUILD.value,
            }
            if (
                revision is None
                or revision.reconstruction_job_id != job_id
                or revision.parent_project_id
                != await session.scalar(
                    select(ReconstructionProject.project_id).where(
                        ReconstructionProject.id == job.reconstruction_project_id
                    )
                )
                or revision.source_manifest_sha256 != job.manifest_sha256
                or {item.profile for item in validation_results} != required_profiles
                or any(
                    item.status != ValidationExecutionStatus.SUCCEEDED.value
                    or item.exit_code != 0
                    or not item.cleanup_succeeded
                    or item.archive_sha256 != revision.archive_sha256
                    for item in validation_results
                )
            ):
                raise ReconstructionStageTransitionError(
                    "Packaging requires all mandatory gates to pass for the exact revision."
                )
            stage_input_data = {
                "parent_project_id": str(revision.parent_project_id),
                "source_manifest_sha256": revision.source_manifest_sha256,
                "generated_revision_id": str(revision.id),
                "generated_revision_number": revision.revision_number,
                "analysis_report_id": str(revision.analysis_report_id),
                "analysis_report_revision": revision.analysis_report_revision,
                "analysis_report_sha256": revision.analysis_report_sha256,
                "reconstruction_plan_id": str(revision.reconstruction_plan_id),
                "reconstruction_plan_revision": revision.reconstruction_plan_revision,
                "reconstruction_plan_sha256": revision.reconstruction_plan_sha256,
                "generated_archive_sha256": revision.archive_sha256,
                "generated_manifest_sha256": revision.file_manifest_sha256,
                "validation_attempt_number": validation_checkpoint.attempt_count,
                "validation_result_ids": sorted(str(item.id) for item in validation_results),
                "mandatory_profile_versions": {
                    item.profile: item.profile_version for item in validation_results
                },
                "outcome": (
                    ReconstructionOutcome.PARTIAL.value
                    if revision.limitation_codes
                    else ReconstructionOutcome.SUCCESS.value
                ),
            }
        elif validation_profile is not None or generated_gates:
            raise ReconstructionStageTransitionError(
                "A validation profile can be selected only for the validation stage."
            )
        checkpoint = await _checkpoint(session, job_id, stage)
        now = datetime.now(UTC)
        if checkpoint is None:
            completed = (
                await session.scalars(
                    select(ReconstructionStageCheckpoint.stage).where(
                        ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                        ReconstructionStageCheckpoint.status.in_(
                            {
                                ReconstructionCheckpointStatus.SUCCEEDED,
                                ReconstructionCheckpointStatus.SKIPPED,
                            }
                        ),
                    )
                )
            ).all()
            next_index = len(completed)
            if next_index >= len(_STAGE_ORDER) or _STAGE_ORDER[next_index] != stage:
                raise ReconstructionStageTransitionError("Stages must begin in lifecycle order.")
            checkpoint = ReconstructionStageCheckpoint(
                reconstruction_job_id=job_id,
                stage=stage,
                status=ReconstructionCheckpointStatus.RUNNING,
                attempt_count=1,
                max_attempts=max_attempts,
                started_at=now,
                checkpoint_data=stage_input_data,
            )
            session.add(checkpoint)
        elif checkpoint.status == ReconstructionCheckpointStatus.FAILED:
            if checkpoint.max_attempts != max_attempts:
                raise ReconstructionStageTransitionError("A retry must retain its attempt limit.")
            if checkpoint.attempt_count >= checkpoint.max_attempts:
                raise ReconstructionStageTransitionError(
                    "The stage has exhausted its attempt limit."
                )
            if job.current_stage != stage:
                raise ReconstructionStageTransitionError(
                    "Only the failed current stage can be retried."
                )
            if stage_input_data is not None:
                checkpoint_data = checkpoint.checkpoint_data or {}
                if stage in {
                    ReconstructionStage.VALIDATION,
                    ReconstructionStage.GENERATION,
                    ReconstructionStage.PACKAGING,
                }:
                    inputs_match = all(
                        checkpoint_data.get(key) == value for key, value in stage_input_data.items()
                    )
                else:
                    inputs_match = _checkpoint_input_data(checkpoint_data) == stage_input_data
                if not inputs_match:
                    raise ReconstructionStageTransitionError(
                        "A retry must use the stage's originally pinned input artifacts."
                    )
            checkpoint.status = ReconstructionCheckpointStatus.RUNNING
            checkpoint.attempt_count += 1
            checkpoint.started_at = now
            checkpoint.finished_at = None
            checkpoint.last_error_code = None
            checkpoint.last_error = None
        elif (
            stage
            in {
                ReconstructionStage.CLASSIFICATION,
                ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
                ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            }
            and checkpoint.status == ReconstructionCheckpointStatus.RUNNING
            and job.current_stage == stage
            and checkpoint.recovery_count > 0
            and (
                stage_input_data is None
                or _checkpoint_input_data(checkpoint.checkpoint_data) == stage_input_data
            )
        ) or (
            stage in {ReconstructionStage.PLANNING, ReconstructionStage.GENERATION}
            and checkpoint.status == ReconstructionCheckpointStatus.RUNNING
            and job.current_stage == stage
            and stage_input_data is not None
            and isinstance(checkpoint.checkpoint_data, dict)
            and all(
                checkpoint.checkpoint_data.get(key) == value
                for key, value in stage_input_data.items()
            )
        ):
            return checkpoint
        elif (
            stage == ReconstructionStage.GENERATION
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            if (
                job.current_stage is not None
                or checkpoint.max_attempts != max_attempts
                or stage_input_data is None
                or any(checkpoint_data.get(key) != value for key, value in stage_input_data.items())
            ):
                raise ReconstructionStageTransitionError(
                    "A completed generation stage cannot be replayed with different inputs."
                )
            return checkpoint
        elif (
            stage == ReconstructionStage.PLANNING
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            if (
                job.current_stage is not None
                or checkpoint.max_attempts != max_attempts
                or stage_input_data is None
                or any(checkpoint_data.get(key) != value for key, value in stage_input_data.items())
            ):
                raise ReconstructionStageTransitionError(
                    "A completed planning stage cannot be replayed with different inputs."
                )
            return checkpoint
        elif (
            stage == ReconstructionStage.VALIDATION
            and checkpoint.status == ReconstructionCheckpointStatus.RUNNING
            and job.current_stage == stage
            and isinstance(checkpoint.checkpoint_data, dict)
            and stage_input_data is not None
            and all(
                checkpoint.checkpoint_data.get(key) == value
                for key, value in stage_input_data.items()
            )
        ):
            return checkpoint
        elif (
            stage == ReconstructionStage.VALIDATION
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            if (
                job.current_stage is not None
                or checkpoint.max_attempts != max_attempts
                or stage_input_data is None
                or any(checkpoint_data.get(key) != value for key, value in stage_input_data.items())
            ):
                raise ReconstructionStageTransitionError(
                    "A completed validation stage cannot be replayed with different inputs."
                )
            return checkpoint
        elif (
            stage == ReconstructionStage.PACKAGING
            and checkpoint.status == ReconstructionCheckpointStatus.RUNNING
            and job.current_stage == stage
            and isinstance(checkpoint.checkpoint_data, dict)
            and stage_input_data is not None
            and all(
                checkpoint.checkpoint_data.get(key) == value
                for key, value in stage_input_data.items()
            )
        ):
            return checkpoint
        elif (
            stage == ReconstructionStage.PACKAGING
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            if (
                job.current_stage is not None
                or checkpoint.max_attempts != max_attempts
                or stage_input_data is None
                or any(checkpoint_data.get(key) != value for key, value in stage_input_data.items())
            ):
                raise ReconstructionStageTransitionError(
                    "A completed packaging stage cannot be replayed with different inputs."
                )
            return checkpoint
        else:
            raise ReconstructionStageTransitionError(
                "Only the next stage in lifecycle order or a failed stage can be started."
            )
        job.current_stage = stage
        await session.flush()
    return checkpoint


async def bind_reconstruction_generation_processing_claim(
    session: AsyncSession,
    *,
    job_id: UUID,
    operation_id: UUID,
    lease_generation: int,
    lease_owner: str,
) -> ReconstructionStageCheckpoint:
    """Advance the generation fence when a durable processing claim is recovered."""

    _ensure_inactive_transaction(session, "Generation processing-claim binding")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.GENERATION)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.GENERATION
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        ):
            raise ReconstructionStageTransitionError(
                "Only an active generation checkpoint can bind a processing claim."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError(
                "The generation checkpoint input lineage is malformed."
            )
        try:
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Generation processing-claim parent lineage is malformed."
            ) from error
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == operation_id,
                ProcessingOperation.reconstruction_job_id == job_id,
                ProcessingOperation.project_id == parent_project_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_GENERATION,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == lease_generation,
                ProcessingOperation.lease_owner == lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ReconstructionStageTransitionError(
                "The generation processing claim is stale or no longer active."
            )
        prior_stage_attempt = checkpoint_data.get("processing_stage_attempt_number")
        prior_lease_generation = checkpoint_data.get("processing_lease_generation")
        if prior_stage_attempt == checkpoint.attempt_count:
            if (
                not isinstance(prior_lease_generation, int)
                or lease_generation < prior_lease_generation
            ):
                raise ReconstructionStageTransitionError(
                    "A stale generation processing claim cannot take ownership."
                )
            if lease_generation > prior_lease_generation:
                if checkpoint.attempt_count >= checkpoint.max_attempts:
                    raise ReconstructionStageTransitionError(
                        "Generation exhausted its checkpoint attempt limit during recovery."
                    )
                checkpoint.attempt_count += 1
                checkpoint.recovery_count += 1
                checkpoint.started_at = datetime.now(UTC)
        elif prior_stage_attempt is not None and (
            not isinstance(prior_stage_attempt, int)
            or prior_stage_attempt > checkpoint.attempt_count
        ):
            raise ReconstructionGenerationArtifactError(
                "Generation processing-claim evidence is inconsistent."
            )

        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "processing_operation_id": str(operation_id),
            "processing_lease_owner": lease_owner,
            "processing_stage_attempt_number": checkpoint.attempt_count,
            "processing_lease_generation": lease_generation,
        }
        return checkpoint


async def bind_reconstruction_validation_processing_claim(
    session: AsyncSession,
    *,
    job_id: UUID,
    operation_id: UUID,
    lease_generation: int,
    lease_owner: str,
) -> ReconstructionStageCheckpoint:
    """Advance the validation fence when a durable validation claim is recovered."""

    _ensure_inactive_transaction(session, "Validation processing-claim binding")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.VALIDATION)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.VALIDATION
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        ):
            raise ReconstructionStageTransitionError(
                "Only an active validation checkpoint can bind a processing claim."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError(
                "The validation checkpoint input lineage is malformed."
            )
        try:
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Validation processing-claim parent lineage is malformed."
            ) from error
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == operation_id,
                ProcessingOperation.reconstruction_job_id == job_id,
                ProcessingOperation.project_id == parent_project_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == lease_generation,
                ProcessingOperation.lease_owner == lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ReconstructionStageTransitionError(
                "The validation processing claim is stale or no longer active."
            )
        prior_stage_attempt = checkpoint_data.get("processing_stage_attempt_number")
        prior_lease_generation = checkpoint_data.get("processing_lease_generation")
        if prior_stage_attempt == checkpoint.attempt_count:
            if (
                not isinstance(prior_lease_generation, int)
                or lease_generation < prior_lease_generation
            ):
                raise ReconstructionStageTransitionError(
                    "A stale validation processing claim cannot take ownership."
                )
            if lease_generation > prior_lease_generation:
                if checkpoint.attempt_count >= checkpoint.max_attempts:
                    raise ReconstructionStageTransitionError(
                        "Validation exhausted its checkpoint attempt limit during recovery."
                    )
                checkpoint.attempt_count += 1
                checkpoint.recovery_count += 1
                checkpoint.started_at = datetime.now(UTC)
        elif prior_stage_attempt is not None and (
            not isinstance(prior_stage_attempt, int)
            or prior_stage_attempt > checkpoint.attempt_count
        ):
            raise ReconstructionGenerationArtifactError(
                "Validation processing-claim evidence is inconsistent."
            )

        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "processing_operation_id": str(operation_id),
            "processing_lease_owner": lease_owner,
            "processing_stage_attempt_number": checkpoint.attempt_count,
            "processing_lease_generation": lease_generation,
        }
        return checkpoint


async def bind_reconstruction_packaging_processing_claim(
    session: AsyncSession,
    *,
    job_id: UUID,
    operation_id: UUID,
    lease_generation: int,
    lease_owner: str,
) -> ReconstructionStageCheckpoint:
    """Advance the packaging fence when a durable packaging claim is recovered."""

    _ensure_inactive_transaction(session, "Packaging processing-claim binding")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PACKAGING)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.PACKAGING
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        ):
            raise ReconstructionStageTransitionError(
                "Only an active packaging checkpoint can bind a processing claim."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError("Package checkpoint lineage is malformed.")
        try:
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
            revision_id = UUID(str(checkpoint_data["generated_revision_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Package processing-claim parent lineage is malformed."
            ) from error
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == operation_id,
                ProcessingOperation.reconstruction_job_id == job_id,
                ProcessingOperation.project_id == parent_project_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == lease_generation,
                ProcessingOperation.lease_owner == lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ReconstructionStageTransitionError(
                "The packaging processing claim is stale or no longer active."
            )
        prior_stage_attempt = checkpoint_data.get("processing_stage_attempt_number")
        prior_lease_generation = checkpoint_data.get("processing_lease_generation")
        if prior_stage_attempt == checkpoint.attempt_count:
            if (
                not isinstance(prior_lease_generation, int)
                or lease_generation < prior_lease_generation
            ):
                raise ReconstructionStageTransitionError(
                    "A stale packaging processing claim cannot take ownership."
                )
            if lease_generation > prior_lease_generation:
                if checkpoint.attempt_count >= checkpoint.max_attempts:
                    raise ReconstructionStageTransitionError(
                        "Packaging exhausted its checkpoint attempt limit during recovery."
                    )
                checkpoint.attempt_count += 1
                checkpoint.recovery_count += 1
                checkpoint.started_at = datetime.now(UTC)
        elif prior_stage_attempt is not None and (
            not isinstance(prior_stage_attempt, int)
            or prior_stage_attempt > checkpoint.attempt_count
        ):
            raise ReconstructionGenerationArtifactError(
                "Packaging processing-claim evidence is inconsistent."
            )
        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "output_package_id": str(
                uuid5(
                    revision_id,
                    f"{_OUTPUT_PACKAGE_VERSION}:{checkpoint.attempt_count}",
                )
            ),
            "package_attempt_number": checkpoint.attempt_count,
            "processing_operation_id": str(operation_id),
            "processing_lease_owner": lease_owner,
            "processing_stage_attempt_number": checkpoint.attempt_count,
            "processing_lease_generation": lease_generation,
        }
        return checkpoint


async def persist_generated_project_validation_result(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    result: ValidationExecutionResult,
) -> GeneratedProjectValidationResult:
    """Persist one bounded profile result under the exact validation attempt fence."""

    _ensure_inactive_transaction(session, "Generated validation result persistence")
    if result.profile not in {
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    }:
        raise ReconstructionValidationExecutionError("Generated validation profile is invalid.")
    if (
        re.fullmatch(r"[0-9a-f]{64}", result.input_sha256) is None
        or re.fullmatch(r"[0-9a-f]{64}", result.source_manifest_sha256) is None
        or len(result.diagnostics) > 80
        or any(len(diagnostic) > 320 for diagnostic in result.diagnostics)
    ):
        raise ReconstructionValidationExecutionError("Generated validation evidence is malformed.")

    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.VALIDATION)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.VALIDATION
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
            or not await _generation_processing_claim_is_current(
                session,
                job_id,
                checkpoint,
                ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            )
        ):
            raise ReconstructionStageTransitionError(
                "Generated validation result belongs to a stale attempt."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError("Generated validation lineage is missing.")
        try:
            revision_id = UUID(str(checkpoint_data["generated_revision_id"]))
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Generated validation lineage is malformed."
            ) from error
        revision = await session.get(GeneratedProjectRevision, revision_id)
        if (
            revision is None
            or revision.reconstruction_job_id != job_id
            or revision.parent_project_id != parent_project_id
            or revision.archive_sha256 != checkpoint_data.get("generated_archive_sha256")
            or revision.source_manifest_sha256 != job.manifest_sha256
            or result.source_manifest_sha256 != revision.source_manifest_sha256
        ):
            raise ReconstructionGenerationArtifactError(
                "Generated validation evidence does not match the pinned revision."
            )
        existing = await session.scalar(
            select(GeneratedProjectValidationResult)
            .where(
                GeneratedProjectValidationResult.generated_project_revision_id == revision_id,
                GeneratedProjectValidationResult.profile == result.profile.value,
                GeneratedProjectValidationResult.validation_attempt_number == attempt_number,
            )
            .with_for_update()
        )
        if existing is not None:
            if (
                existing.input_sha256 == result.input_sha256
                and existing.status == result.status.value
                and existing.profile_version == result.profile_version
                and existing.runtime_version == result.runtime_version
            ):
                return existing
            raise ReconstructionGenerationArtifactError(
                "An immutable validation result already exists with different evidence."
            )
        record = GeneratedProjectValidationResult(
            parent_project_id=parent_project_id,
            reconstruction_job_id=job_id,
            generated_project_revision_id=revision_id,
            validation_attempt_number=attempt_number,
            execution_id=result.execution_id,
            profile=result.profile.value,
            profile_version=result.profile_version,
            runtime_version=result.runtime_version,
            source_manifest_sha256=result.source_manifest_sha256,
            archive_sha256=revision.archive_sha256,
            input_sha256=result.input_sha256,
            status=result.status.value,
            exit_code=result.exit_code,
            cleanup_succeeded=result.cleanup_succeeded,
            diagnostics=list(sanitize_diagnostics(result.diagnostics, ValidationLimits())),
        )
        session.add(record)
        await session.flush()
        return record


async def finalize_generated_project_validation(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
) -> bool:
    """Complete mandatory gates together and record the final repair decision."""

    _ensure_inactive_transaction(session, "Generated validation finalization")
    required_profiles = {
        ValidationProfile.GENERATED_PROJECT_SECURITY.value,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK.value,
        ValidationProfile.GENERATED_PROJECT_BUILD.value,
    }
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.VALIDATION)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.VALIDATION
            or checkpoint is None
            or checkpoint.attempt_count != attempt_number
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or not await _generation_processing_claim_is_current(
                session,
                job_id,
                checkpoint,
                ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            )
        ):
            raise ReconstructionStageTransitionError(
                "Generated validation finalization belongs to a stale attempt."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError("Generated validation lineage is missing.")
        try:
            revision_id = UUID(str(checkpoint_data["generated_revision_id"]))
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Generated validation lineage is malformed."
            ) from error
        revision = await session.get(GeneratedProjectRevision, revision_id)
        if (
            revision is None
            or revision.reconstruction_job_id != job_id
            or revision.parent_project_id != parent_project_id
            or revision.archive_sha256 != checkpoint_data.get("generated_archive_sha256")
            or revision.source_manifest_sha256 != job.manifest_sha256
        ):
            raise ReconstructionGenerationArtifactError(
                "Validation records no longer match their immutable generated revision."
            )
        results = list(
            (
                await session.scalars(
                    select(GeneratedProjectValidationResult)
                    .where(
                        GeneratedProjectValidationResult.generated_project_revision_id
                        == revision_id,
                        GeneratedProjectValidationResult.validation_attempt_number
                        == attempt_number,
                    )
                    .order_by(GeneratedProjectValidationResult.profile)
                    .with_for_update()
                )
            ).all()
        )
        results_by_profile = {result.profile: result for result in results}
        all_profiles_present = set(results_by_profile) == required_profiles
        all_profiles_succeeded = all_profiles_present and all(
            result.status == ValidationExecutionStatus.SUCCEEDED.value
            and result.cleanup_succeeded
            and result.exit_code == 0
            and result.parent_project_id == parent_project_id
            and result.reconstruction_job_id == job_id
            and result.source_manifest_sha256 == revision.source_manifest_sha256
            and result.archive_sha256 == revision.archive_sha256
            for result in results
        )
        gate_summary = [
            {
                "profile": result.profile,
                "profile_version": result.profile_version,
                "runtime_version": result.runtime_version,
                "input_sha256": result.input_sha256,
                "status": result.status,
                "exit_code": result.exit_code,
                "cleanup_succeeded": result.cleanup_succeeded,
                "diagnostics": result.diagnostics,
            }
            for result in results
        ]
        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "mandatory_gate_results": gate_summary,
            "mandatory_gates_succeeded": all_profiles_succeeded,
        }
        checkpoint.finished_at = datetime.now(UTC)
        if not all_profiles_succeeded:
            checkpoint.status = ReconstructionCheckpointStatus.FAILED
            checkpoint.last_error_code = "MANDATORY_GENERATED_VALIDATION_FAILED"
            checkpoint.last_error = "A mandatory generated-project validation gate failed."
            job.status = ReconstructionJobStatus.FAILED
            job.outcome = ReconstructionOutcome.FAILURE
            job.current_stage = None
            findings = [
                f"{item['profile']}:{item['status']}"
                for item in gate_summary
                if item["status"] != ValidationExecutionStatus.SUCCEEDED.value
                or not item["cleanup_succeeded"]
            ]
            session.add(
                ReconstructionRepairAttempt(
                    parent_project_id=parent_project_id,
                    reconstruction_job_id=job_id,
                    attempt_number=await _next_repair_attempt_number(session, job_id),
                    source_revision_id=revision_id,
                    resulting_revision_id=None,
                    status=ReconstructionRepairStatus.SKIPPED,
                    reason_code="no_approved_deterministic_repair",
                    triggering_findings=findings or ["mandatory_gate_evidence_incomplete"],
                )
            )
            return False

        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        job.current_stage = None
        applied_repairs = await session.scalar(
            select(func.count(ReconstructionRepairAttempt.id)).where(
                ReconstructionRepairAttempt.reconstruction_job_id == job_id,
                ReconstructionRepairAttempt.status == ReconstructionRepairStatus.APPLIED,
            )
        )
        reason_code = (
            "repaired_revision_passed_all_gates"
            if applied_repairs
            else "no_approved_deterministic_repair_required"
        )
        repair_checkpoint = await _checkpoint(session, job_id, ReconstructionStage.REPAIR)
        if repair_checkpoint is None:
            session.add(
                ReconstructionStageCheckpoint(
                    reconstruction_job_id=job_id,
                    stage=ReconstructionStage.REPAIR,
                    status=(
                        ReconstructionCheckpointStatus.SUCCEEDED
                        if applied_repairs
                        else ReconstructionCheckpointStatus.SKIPPED
                    ),
                    attempt_count=applied_repairs or 0,
                    max_attempts=MAX_REPAIR_ATTEMPTS,
                    finished_at=datetime.now(UTC),
                    checkpoint_data={
                        "source_revision_id": str(revision_id),
                        "reason_code": reason_code,
                    },
                )
            )
        if not applied_repairs:
            session.add(
                ReconstructionRepairAttempt(
                    parent_project_id=parent_project_id,
                    reconstruction_job_id=job_id,
                    attempt_number=await _next_repair_attempt_number(session, job_id),
                    source_revision_id=revision_id,
                    resulting_revision_id=None,
                    status=ReconstructionRepairStatus.SKIPPED,
                    reason_code=reason_code,
                    triggering_findings=[],
                )
            )
        return True


async def complete_reconstruction_stage(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    attempt_number: int,
    checkpoint_data: dict[str, object] | None = None,
) -> ReconstructionStageCheckpoint:
    _ensure_inactive_transaction(session, "Reconstruction stage completion")
    if stage in {
        ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        ReconstructionStage.PLANNING,
    }:
        raise ReconstructionStageTransitionError(
            "Behavior analysis and planning must complete with their immutable artifact."
        )
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        ):
            raise ReconstructionStageTransitionError("Only a running stage can be completed.")
        if checkpoint.attempt_count != attempt_number:
            raise ReconstructionStageTransitionError("The stage attempt is stale.")
        if stage in _ANALYSIS_STAGES and not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        ):
            raise ReconstructionStageTransitionError("The analysis processing lease is stale.")
        if (
            stage == ReconstructionStage.VALIDATION
            and isinstance(checkpoint.checkpoint_data, dict)
            and checkpoint.checkpoint_data.get("source_kind") == "generated_project"
        ):
            raise ReconstructionStageTransitionError(
                "Generated validation must complete all mandatory isolated profiles together."
            )
        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        checkpoint.checkpoint_data = checkpoint_data
        checkpoint.finished_at = datetime.now(UTC)
        job.current_stage = None
    return checkpoint


async def fail_reconstruction_stage(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    attempt_number: int,
    error_code: str,
    error: str,
    checkpoint_data: dict[str, object] | None = None,
) -> ReconstructionStageCheckpoint:
    _ensure_inactive_transaction(session, "Reconstruction stage failure recording")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
        ):
            raise ReconstructionStageTransitionError("Only a running stage can fail.")
        if checkpoint.attempt_count != attempt_number:
            raise ReconstructionStageTransitionError("The stage attempt is stale.")
        if stage in _ANALYSIS_STAGES and not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        ):
            raise ReconstructionStageTransitionError("The analysis processing lease is stale.")
        await _require_current_stage_lease(session, job_id, stage, checkpoint)
        now = datetime.now(UTC)
        session.add(
            ReconstructionStageAttempt(
                reconstruction_job_id=job_id,
                stage=stage,
                attempt_number=checkpoint.attempt_count,
                error_code=error_code[:100],
                error=error[:2000],
                failed_at=now,
            )
        )
        checkpoint.status = ReconstructionCheckpointStatus.FAILED
        if checkpoint_data is not None:
            checkpoint.checkpoint_data = checkpoint_data
        checkpoint.finished_at = now
        checkpoint.last_error_code = error_code[:100]
        checkpoint.last_error = error[:2000]
    return checkpoint


async def fail_reconstruction_job_after_stage(
    session: AsyncSession,
    *,
    job_id: UUID,
    stage: ReconstructionStage,
    attempt_number: int,
    permanent: bool,
) -> ReconstructionJob:
    """Make an exhausted or deterministically invalid workflow terminally failed."""

    _ensure_inactive_transaction(session, "Reconstruction job failure finalization")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.FAILED
            or checkpoint.attempt_count != attempt_number
            or (not permanent and checkpoint.attempt_count < checkpoint.max_attempts)
        ):
            raise ReconstructionStageTransitionError(
                "Only a failed terminal stage attempt can fail its reconstruction job."
            )
        await _require_current_stage_lease(session, job_id, stage, checkpoint)
        await close_reconstruction_processing_operations(
            session,
            job_id,
            error_code="RECONSTRUCTION_JOB_FAILED",
            error="A reconstruction stage failed permanently or exhausted its attempts.",
        )
        job.status = ReconstructionJobStatus.FAILED
        job.outcome = ReconstructionOutcome.FAILURE
        job.current_stage = None
    return job


async def recover_reconstruction_job(
    session: AsyncSession, job_id: UUID
) -> ReconstructionStageCheckpoint:
    _ensure_inactive_transaction(session, "Reconstruction job recovery")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status != ReconstructionJobStatus.RUNNING or job.current_stage is None:
            raise ReconstructionJobTransitionError(
                "Only a running job with a current stage can recover."
            )
        checkpoint = await _checkpoint(session, job_id, job.current_stage)
        if (
            checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count >= checkpoint.max_attempts
        ):
            raise ReconstructionStageTransitionError(
                "The current stage has no running checkpoint to resume."
            )
        job.recovery_count += 1
        checkpoint.recovery_count += 1
        checkpoint.attempt_count += 1
        checkpoint.started_at = datetime.now(UTC)
        await session.flush()
    return checkpoint


async def persist_analysis_report_and_plan(
    session: AsyncSession,
    *,
    job_id: UUID,
    report_payload: dict[str, object],
    plan_payload: dict[str, object],
) -> tuple[AnalysisReport, ReconstructionPlan]:
    _ensure_inactive_transaction(session, "Analysis artifact persistence")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status != ReconstructionJobStatus.RUNNING:
            raise ReconstructionAnalysisArtifactError("Reports and plans require a running job.")
        existing = await session.scalar(
            select(AnalysisReport.id).where(
                AnalysisReport.reconstruction_job_id == job_id, AnalysisReport.revision == 1
            )
        )
        if existing is not None:
            raise ReconstructionAnalysisArtifactError(
                "Initial report and plan are already persisted."
            )
        report = AnalysisReport(
            reconstruction_job_id=job_id,
            revision=1,
            source_manifest_sha256=job.manifest_sha256,
            payload=report_payload,
            content_sha256=canonical_artifact_sha256(report_payload),
            payload_schema_version=DEFAULT_PAYLOAD_SCHEMA_VERSION,
            canonicalization_version=DEFAULT_CANONICALIZATION_VERSION,
        )
        session.add(report)
        await session.flush()
        plan = ReconstructionPlan(
            reconstruction_job_id=job_id,
            analysis_report_id=report.id,
            analysis_report_revision=report.revision,
            analysis_report_sha256=report.content_sha256,
            revision=1,
            source_manifest_sha256=job.manifest_sha256,
            payload=plan_payload,
            content_sha256=canonical_artifact_sha256(plan_payload),
            payload_schema_version=DEFAULT_PAYLOAD_SCHEMA_VERSION,
            canonicalization_version=DEFAULT_CANONICALIZATION_VERSION,
            strategy=job.strategy,
        )
        session.add(plan)
        await session.flush()
        job.analysis_report_id = report.id
        job.reconstruction_plan_id = plan.id
    return report, plan


async def persist_analysis_report_only(
    session: AsyncSession,
    *,
    job_id: UUID,
    report_payload: dict[str, object],
    stage: ReconstructionStage | None = None,
    attempt_number: int | None = None,
) -> AnalysisReport:
    """Persist immutable source-analysis evidence before a later milestone creates a plan."""

    _ensure_inactive_transaction(session, "Analysis report persistence")
    if (stage is None) != (attempt_number is None):
        raise ValueError("Report checkpoint stage and attempt number must be provided together.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status != ReconstructionJobStatus.RUNNING:
            raise ReconstructionAnalysisArtifactError("Reports require a running job.")
        if stage is not None and attempt_number is not None:
            checkpoint = await _checkpoint(session, job_id, stage)
            if (
                job.current_stage != stage
                or checkpoint is None
                or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
                or checkpoint.attempt_count != attempt_number
                or not await _generation_processing_claim_is_current(
                    session,
                    job_id,
                    checkpoint,
                    ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                )
            ):
                raise ReconstructionStageTransitionError(
                    "The report stage attempt is stale or no longer active."
                )
        existing = await session.scalar(
            select(AnalysisReport.id).where(
                AnalysisReport.reconstruction_job_id == job_id,
                AnalysisReport.revision == 1,
            )
        )
        if existing is not None:
            raise ReconstructionAnalysisArtifactError("The initial report is already persisted.")
        if job.analysis_report_id is not None or job.reconstruction_plan_id is not None:
            raise ReconstructionAnalysisArtifactError(
                "A report-only revision cannot replace existing analysis artifacts."
            )
        report = AnalysisReport(
            reconstruction_job_id=job_id,
            revision=1,
            source_manifest_sha256=job.manifest_sha256,
            payload=report_payload,
            content_sha256=canonical_artifact_sha256(report_payload),
            payload_schema_version=DEFAULT_PAYLOAD_SCHEMA_VERSION,
            canonicalization_version=DEFAULT_CANONICALIZATION_VERSION,
        )
        session.add(report)
        await session.flush()
        job.analysis_report_id = report.id
    return report


async def persist_enriched_analysis_report(
    session: AsyncSession,
    *,
    job_id: UUID,
    parent_report_id: UUID,
    parent_report_sha256: str,
    report_payload: dict[str, object],
    attempt_number: int,
) -> AnalysisReport:
    """Atomically append a complete enriched snapshot and finish its analysis checkpoint."""

    _ensure_inactive_transaction(session, "Enriched analysis report persistence")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.BEHAVIOR_UI_ANALYSIS)
        expected_content_sha256 = canonical_artifact_sha256(report_payload)
        if (
            checkpoint is not None
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
            and checkpoint.attempt_count == attempt_number
        ):
            existing = await session.scalar(
                select(AnalysisReport).where(
                    AnalysisReport.reconstruction_job_id == job_id,
                    AnalysisReport.revision == 2,
                )
            )
            checkpoint_data = checkpoint.checkpoint_data or {}
            if (
                existing is not None
                and existing.content_sha256 == expected_content_sha256
                and existing.parent_report_id == parent_report_id
                and existing.parent_report_revision == 1
                and existing.parent_report_sha256 == parent_report_sha256
                and checkpoint_data.get("report_id") == str(existing.id)
                and checkpoint_data.get("content_sha256") == expected_content_sha256
                and checkpoint_data.get("parent_report_id") == str(parent_report_id)
                and checkpoint_data.get("parent_report_sha256") == parent_report_sha256
            ):
                return existing
            raise ReconstructionAnalysisArtifactError(
                "A completed behavior-analysis attempt cannot be finalized with different content."
            )

        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.BEHAVIOR_UI_ANALYSIS
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "The behavior-analysis report attempt is stale or no longer active."
            )
        if not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        ):
            raise ReconstructionStageTransitionError(
                "The behavior-analysis processing lease is stale."
            )

        parent = await session.scalar(
            select(AnalysisReport)
            .where(
                AnalysisReport.id == parent_report_id,
                AnalysisReport.reconstruction_job_id == job_id,
                AnalysisReport.revision == 1,
            )
            .with_for_update()
        )
        if (
            parent is None
            or parent.content_sha256 != parent_report_sha256
            or parent.source_manifest_sha256 != job.manifest_sha256
            or job.analysis_report_id != parent.id
        ):
            raise ReconstructionAnalysisArtifactError(
                "The enriched report parent does not match the pinned M12.3 source report."
            )
        expected_checkpoint_data = {
            "source_report_id": str(parent.id),
            "source_report_sha256": parent.content_sha256,
            "source_manifest_sha256": job.manifest_sha256,
        }
        if _checkpoint_input_data(checkpoint.checkpoint_data) != expected_checkpoint_data:
            raise ReconstructionAnalysisArtifactError(
                "The behavior-analysis checkpoint input lineage does not match its report parent."
            )
        if any(
            key not in report_payload or report_payload[key] != value
            for key, value in parent.payload.items()
        ) or not any(key not in parent.payload for key in report_payload):
            raise ReconstructionAnalysisArtifactError(
                "An enriched report must be a complete source snapshot with new evidence."
            )
        existing_revision = await session.scalar(
            select(AnalysisReport.id).where(
                AnalysisReport.reconstruction_job_id == job_id,
                AnalysisReport.revision > 1,
            )
        )
        if existing_revision is not None:
            raise ReconstructionAnalysisArtifactError(
                "An enriched report revision already exists for this behavior-analysis stage."
            )

        report = AnalysisReport(
            reconstruction_job_id=job_id,
            revision=2,
            source_manifest_sha256=job.manifest_sha256,
            payload=report_payload,
            content_sha256=expected_content_sha256,
            payload_schema_version=DEFAULT_PAYLOAD_SCHEMA_VERSION,
            canonicalization_version=DEFAULT_CANONICALIZATION_VERSION,
            parent_report_id=parent.id,
            parent_report_revision=parent.revision,
            parent_report_sha256=parent.content_sha256,
        )
        session.add(report)
        await session.flush()
        job.analysis_report_id = report.id
        checkpoint.checkpoint_data = {
            "attempt_number": attempt_number,
            "source_manifest_sha256": job.manifest_sha256,
            "parent_report_id": str(parent.id),
            "parent_report_sha256": parent.content_sha256,
            "report_id": str(report.id),
            "report_revision": report.revision,
            "content_sha256": report.content_sha256,
        }
        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        checkpoint.finished_at = datetime.now(UTC)
        job.current_stage = None
    return report


async def persist_reconstruction_plan(
    session: AsyncSession,
    *,
    job_id: UUID,
    analysis_report_id: UUID,
    analysis_report_sha256: str,
    plan_payload: dict[str, object],
    attempt_number: int,
) -> ReconstructionPlan:
    """Persist caller-produced plan data against the exact report without planning logic."""

    _ensure_inactive_transaction(session, "Reconstruction plan persistence")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PLANNING)
        expected_content_sha256 = canonical_artifact_sha256(plan_payload)
        if (
            checkpoint is not None
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
            and checkpoint.attempt_count == attempt_number
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            raw_plan_id = checkpoint_data.get("plan_id")
            try:
                existing_plan_id = UUID(raw_plan_id) if isinstance(raw_plan_id, str) else None
            except ValueError:
                existing_plan_id = None
            existing = (
                await session.get(ReconstructionPlan, existing_plan_id)
                if existing_plan_id is not None
                else None
            )
            if (
                existing is not None
                and existing.content_sha256 == expected_content_sha256
                and existing.analysis_report_id == analysis_report_id
                and existing.analysis_report_sha256 == analysis_report_sha256
                and existing.source_manifest_sha256 == job.manifest_sha256
                and existing.strategy == job.strategy
                and checkpoint_data.get("content_sha256") == expected_content_sha256
            ):
                return existing
            raise ReconstructionAnalysisArtifactError(
                "A completed planning attempt cannot be finalized with different content."
            )

        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.PLANNING
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "The planning attempt is stale or no longer active."
            )
        if not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        ):
            raise ReconstructionStageTransitionError("The planning processing lease is stale.")
        expected_checkpoint_data = {
            "analysis_report_id": str(analysis_report_id),
            "analysis_report_sha256": analysis_report_sha256,
            "source_manifest_sha256": job.manifest_sha256,
            "strategy": job.strategy.value,
        }
        if _checkpoint_input_data(checkpoint.checkpoint_data) != expected_checkpoint_data:
            raise ReconstructionAnalysisArtifactError(
                "The planning checkpoint input lineage differs from the pinned report."
            )
        if job.analysis_report_id != analysis_report_id:
            raise ReconstructionAnalysisArtifactError(
                "The plan must consume the job's exact enriched report revision."
            )
        report = await get_analysis_report_revision(
            session,
            job_id=job_id,
            report_id=analysis_report_id,
            content_sha256=analysis_report_sha256,
        )
        if report.revision <= 1 or report.source_manifest_sha256 != job.manifest_sha256:
            raise ReconstructionAnalysisArtifactError(
                "Planning requires the current enriched report and pinned source manifest."
            )
        plan_revisions = (
            await session.scalars(
                select(ReconstructionPlan.revision)
                .where(ReconstructionPlan.reconstruction_job_id == job_id)
                .order_by(ReconstructionPlan.revision)
            )
        ).all()
        plan = ReconstructionPlan(
            reconstruction_job_id=job_id,
            analysis_report_id=report.id,
            analysis_report_revision=report.revision,
            analysis_report_sha256=report.content_sha256,
            revision=(max(plan_revisions) if plan_revisions else 0) + 1,
            source_manifest_sha256=job.manifest_sha256,
            payload=plan_payload,
            content_sha256=expected_content_sha256,
            payload_schema_version=DEFAULT_PAYLOAD_SCHEMA_VERSION,
            canonicalization_version=DEFAULT_CANONICALIZATION_VERSION,
            strategy=job.strategy,
        )
        session.add(plan)
        await session.flush()
        job.reconstruction_plan_id = plan.id
        checkpoint.checkpoint_data = {
            "attempt_number": attempt_number,
            "source_manifest_sha256": job.manifest_sha256,
            "analysis_report_id": str(report.id),
            "analysis_report_revision": report.revision,
            "analysis_report_sha256": report.content_sha256,
            "plan_id": str(plan.id),
            "plan_revision": plan.revision,
            "content_sha256": plan.content_sha256,
            "strategy": plan.strategy.value,
        }
        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        checkpoint.finished_at = datetime.now(UTC)
        job.current_stage = None
        if job.reconstruction_mode == ReconstructionMode.RECONSTRUCTION:
            parent_project_id = await session.scalar(
                select(ReconstructionProject.project_id).where(
                    ReconstructionProject.id == job.reconstruction_project_id
                )
            )
            if parent_project_id is None:
                raise ReconstructionGenerationArtifactError(
                    "The parent project for generation dispatch is missing."
                )
            session.add(
                ProcessingOperation(
                    project_id=parent_project_id,
                    reconstruction_job_id=job_id,
                    file_asset_id=None,
                    operation_type=ProcessingOperationType.RECONSTRUCTION_GENERATION,
                    operation_key=f"reconstruction-generation-v1:{job_id}",
                    status=ProcessingOperationStatus.PENDING,
                )
            )
    return plan


async def run_reconstruction_planning(
    session: AsyncSession,
    *,
    job_id: UUID,
    max_attempts: int = 3,
    processing_claim: ProcessingClaim | None = None,
) -> ReconstructionPlan:
    """Plan from the checkpoint-pinned enriched report and persist atomically."""
    _ensure_inactive_transaction(session, "Reconstruction planning")
    checkpoint = await begin_reconstruction_stage(
        session,
        job_id=job_id,
        stage=ReconstructionStage.PLANNING,
        max_attempts=max_attempts,
    )
    if processing_claim is not None and checkpoint.status == ReconstructionCheckpointStatus.RUNNING:
        checkpoint = await bind_reconstruction_analysis_processing_claim(
            session,
            job_id=job_id,
            stage=ReconstructionStage.PLANNING,
            claim=processing_claim,
        )
    attempt_number = checkpoint.attempt_count
    try:
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionAnalysisArtifactError(
                "The planning checkpoint has no pinned input lineage."
            )
        report_id_value = checkpoint_data.get("analysis_report_id")
        report_sha256 = checkpoint_data.get("analysis_report_sha256")
        source_manifest_sha256 = checkpoint_data.get("source_manifest_sha256")
        strategy_value = checkpoint_data.get("strategy")
        if (
            not isinstance(report_id_value, str)
            or not report_id_value
            or not isinstance(report_sha256, str)
            or not report_sha256
            or not isinstance(source_manifest_sha256, str)
            or not source_manifest_sha256
            or not isinstance(strategy_value, str)
            or not strategy_value
        ):
            raise ReconstructionAnalysisArtifactError(
                "The planning checkpoint input lineage is malformed."
            )
        try:
            report_id = UUID(report_id_value)
            strategy = ReconstructionStrategy(strategy_value)
        except ValueError as error:
            raise ReconstructionAnalysisArtifactError(
                "The planning checkpoint input lineage is invalid."
            ) from error

        report = await get_analysis_report_revision(
            session,
            job_id=job_id,
            report_id=report_id,
            content_sha256=report_sha256,
        )
        if report.revision <= 1 or report.source_manifest_sha256 != source_manifest_sha256:
            raise ReconstructionAnalysisArtifactError(
                "Planning requires the exact pinned enriched report revision."
            )
        await session.commit()
        plan_result = build_reconstruction_plan(
            report.payload,
            job_id=str(job_id),
            source_manifest_sha256=source_manifest_sha256,
            analysis_report_id=str(report.id),
            analysis_report_revision=report.revision,
            analysis_report_sha256=report.content_sha256,
            strategy=strategy,
            report_payload_schema_version=report.payload_schema_version,
            report_canonicalization_version=report.canonicalization_version,
        )
        return await persist_reconstruction_plan(
            session,
            job_id=job_id,
            analysis_report_id=report.id,
            analysis_report_sha256=report.content_sha256,
            plan_payload=plan_result.payload,
            attempt_number=attempt_number,
        )
    except Exception as error:
        if session.in_transaction():
            await session.rollback()
        await fail_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.PLANNING,
            attempt_number=attempt_number,
            error_code="planning_attempt_failed",
            error=f"Planning attempt failed ({type(error).__name__}).",
        )
        raise


def _validation_checkpoint_data(
    pinned_inputs: Mapping[str, object],
    result: ValidationExecutionResult,
) -> dict[str, object]:
    checkpoint_data = dict(pinned_inputs)
    diagnostics = list(
        sanitize_diagnostics(
            result.diagnostics,
            ValidationLimits(max_output_bytes=8192),
        )[:20]
    )
    checkpoint_data.update(
        {
            "execution_id": str(result.execution_id),
            "status": result.status.value,
            "exit_code": result.exit_code,
            "input_sha256": result.input_sha256,
            "source_manifest_sha256": result.source_manifest_sha256,
            "profile_version": sanitize_diagnostic(result.profile_version, max_chars=64),
            "runtime_version": sanitize_diagnostic(result.runtime_version, max_chars=128),
            "cleanup_succeeded": result.cleanup_succeeded,
            "diagnostics": diagnostics,
        }
    )
    encoded = json.dumps(checkpoint_data, ensure_ascii=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 16_384:
        checkpoint_data["diagnostics"] = []
        encoded = json.dumps(checkpoint_data, ensure_ascii=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 16_384:
        raise ReconstructionStageTransitionError(
            "Validation result metadata exceeds its persistence bound."
        )
    return checkpoint_data


def _validation_result_from_checkpoint(
    checkpoint_data: Mapping[str, object],
) -> ValidationExecutionResult:
    try:
        result = ValidationExecutionResult.model_validate_json(
            json.dumps(
                {
                    "execution_id": checkpoint_data["execution_id"],
                    "profile": checkpoint_data["profile"],
                    "status": checkpoint_data["status"],
                    "exit_code": checkpoint_data["exit_code"],
                    "input_sha256": checkpoint_data["input_sha256"],
                    "source_manifest_sha256": checkpoint_data["source_manifest_sha256"],
                    "profile_version": checkpoint_data["profile_version"],
                    "runtime_version": checkpoint_data["runtime_version"],
                    "diagnostics": checkpoint_data.get("diagnostics", []),
                    "cleanup_succeeded": checkpoint_data["cleanup_succeeded"],
                }
            )
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ReconstructionStageTransitionError(
            "The completed validation checkpoint result is malformed."
        ) from error
    if result.status != ValidationExecutionStatus.SUCCEEDED or not result.cleanup_succeeded:
        raise ReconstructionStageTransitionError(
            "A completed validation checkpoint does not contain a successful result."
        )
    return result


async def run_reconstruction_validation(
    session: AsyncSession,
    *,
    job_id: UUID,
    profile: ValidationProfile,
    max_attempts: int = 3,
) -> ValidationExecutionResult:
    """Run the fixed validation stage and persist only bounded, fenced metadata."""

    _ensure_inactive_transaction(session, "Reconstruction validation")
    if profile in _GENERATED_VALIDATION_PROFILES:
        raise ReconstructionStageTransitionError(
            "Generated output must pass the complete mandatory validation profile set."
        )
    checkpoint = await begin_reconstruction_stage(
        session,
        job_id=job_id,
        stage=ReconstructionStage.VALIDATION,
        max_attempts=max_attempts,
        validation_profile=profile,
    )
    checkpoint_data = checkpoint.checkpoint_data
    if not isinstance(checkpoint_data, dict):
        raise ReconstructionStageTransitionError(
            "The validation checkpoint has no pinned input lineage."
        )
    if checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED:
        return _validation_result_from_checkpoint(checkpoint_data)

    attempt_number = checkpoint.attempt_count
    try:
        from backend.app.services.reconstruction_validation import (
            execute_reconstruction_validation,
        )

        result = await execute_reconstruction_validation(
            session,
            job_id=job_id,
            profile=profile,
        )
        if result.profile != profile or result.source_manifest_sha256 != checkpoint_data.get(
            "source_manifest_sha256"
        ):
            raise ReconstructionStageTransitionError(
                "Validation result lineage does not match the pinned job source."
            )

        result_data = _validation_checkpoint_data(checkpoint_data, result)
        if (
            result.status != ValidationExecutionStatus.SUCCEEDED
            or result.exit_code != 0
            or not result.cleanup_succeeded
        ):
            await fail_reconstruction_stage(
                session,
                job_id=job_id,
                stage=ReconstructionStage.VALIDATION,
                attempt_number=attempt_number,
                error_code="validation_execution_failed",
                error="Isolated validation did not complete successfully.",
                checkpoint_data=result_data,
            )
            raise ReconstructionValidationExecutionError(
                "Isolated validation did not complete successfully."
            )

        await complete_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.VALIDATION,
            attempt_number=attempt_number,
            checkpoint_data=result_data,
        )
        return result
    except ReconstructionValidationExecutionError:
        raise
    except asyncio.CancelledError:
        if session.in_transaction():
            await session.rollback()
        await fail_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.VALIDATION,
            attempt_number=attempt_number,
            error_code="validation_attempt_canceled",
            error="Validation attempt was canceled before successful completion.",
        )
        raise
    except Exception as error:
        if session.in_transaction():
            await session.rollback()
        await fail_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.VALIDATION,
            attempt_number=attempt_number,
            error_code="validation_attempt_failed",
            error=f"Validation attempt failed ({type(error).__name__}).",
        )
        raise


async def get_analysis_report_revision(
    session: AsyncSession,
    *,
    job_id: UUID,
    report_id: UUID | None = None,
    content_sha256: str | None = None,
) -> AnalysisReport:
    """Return the latest or exact report after validating its immutable hash lineage."""

    if (report_id is None) != (content_sha256 is None):
        raise ValueError("Exact report retrieval requires both report ID and content hash.")
    statement = select(AnalysisReport).where(AnalysisReport.reconstruction_job_id == job_id)
    if report_id is not None:
        statement = statement.where(AnalysisReport.id == report_id)
    else:
        statement = statement.order_by(AnalysisReport.revision.desc()).limit(1)
    report = await session.scalar(statement)
    if report is None:
        raise ReconstructionAnalysisArtifactError("The requested analysis report does not exist.")
    job_manifest_sha256 = await session.scalar(
        select(ReconstructionJob.manifest_sha256).where(ReconstructionJob.id == job_id)
    )
    if job_manifest_sha256 is None or report.source_manifest_sha256 != job_manifest_sha256:
        raise ReconstructionAnalysisArtifactError(
            "The persisted analysis report does not match the pinned job manifest."
        )
    if content_sha256 is not None and report.content_sha256 != content_sha256:
        raise ReconstructionAnalysisArtifactError(
            "The requested analysis report hash does not match."
        )
    try:
        calculated_sha256 = canonical_artifact_sha256(
            report.payload,
            payload_schema_version=report.payload_schema_version,
            canonicalization_version=report.canonicalization_version,
        )
    except ValueError as error:
        raise ReconstructionAnalysisArtifactError(
            "The persisted analysis report cannot be canonically verified."
        ) from error
    if calculated_sha256 != report.content_sha256:
        raise ReconstructionAnalysisArtifactError("The persisted analysis report hash is invalid.")

    if report.revision == 1:
        if (
            report.parent_report_id is not None
            or report.parent_report_revision is not None
            or report.parent_report_sha256 is not None
        ):
            raise ReconstructionAnalysisArtifactError(
                "The source report has invalid parent lineage."
            )
        return report

    parent = await session.scalar(
        select(AnalysisReport).where(
            AnalysisReport.id == report.parent_report_id,
            AnalysisReport.reconstruction_job_id == job_id,
            AnalysisReport.revision == report.parent_report_revision,
        )
    )
    if (
        parent is None
        or report.parent_report_revision != 1
        or report.parent_report_sha256 != parent.content_sha256
        or report.source_manifest_sha256 != parent.source_manifest_sha256
        or any(
            key not in report.payload or report.payload[key] != value
            for key, value in parent.payload.items()
        )
    ):
        raise ReconstructionAnalysisArtifactError("The enriched report lineage is invalid.")
    return report


async def get_reconstruction_plan_revision(
    session: AsyncSession,
    *,
    job_id: UUID,
    plan_id: UUID,
) -> ReconstructionPlan:
    """Return an exact plan after checking its report, source manifest, and content hash."""

    plan = await session.scalar(
        select(ReconstructionPlan).where(
            ReconstructionPlan.id == plan_id,
            ReconstructionPlan.reconstruction_job_id == job_id,
        )
    )
    if plan is None:
        raise ReconstructionAnalysisArtifactError(
            "The requested reconstruction plan does not exist."
        )
    job = await session.get(ReconstructionJob, job_id)
    if (
        job is None
        or plan.source_manifest_sha256 != job.manifest_sha256
        or plan.strategy != job.strategy
    ):
        raise ReconstructionAnalysisArtifactError(
            "The persisted reconstruction plan does not match the pinned job."
        )
    if (
        plan.payload_schema_version <= 0
        or plan.canonicalization_version <= 0
        or canonical_artifact_sha256(
            plan.payload,
            payload_schema_version=plan.payload_schema_version,
            canonicalization_version=plan.canonicalization_version,
        )
        != plan.content_sha256
    ):
        raise ReconstructionAnalysisArtifactError(
            "The persisted reconstruction plan hash is invalid."
        )
    report = await get_analysis_report_revision(
        session,
        job_id=job_id,
        report_id=plan.analysis_report_id,
        content_sha256=plan.analysis_report_sha256,
    )
    plan_lineage = plan.payload.get("lineage")
    if (
        not isinstance(plan_lineage, Mapping)
        or plan_lineage.get("job_id") != str(job_id)
        or plan_lineage.get("source_manifest_sha256") != job.manifest_sha256
        or plan_lineage.get("analysis_report_id") != str(report.id)
        or plan_lineage.get("analysis_report_revision") != report.revision
        or plan_lineage.get("analysis_report_sha256") != report.content_sha256
        or plan_lineage.get("strategy") != job.strategy.value
        or plan.analysis_report_revision != report.revision
        or report.revision <= 1
    ):
        raise ReconstructionAnalysisArtifactError(
            "The persisted reconstruction plan report lineage is invalid."
        )
    return plan


async def reserve_generated_project_storage_intents(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    stage: ReconstructionStage = ReconstructionStage.GENERATION,
    revision_id: UUID,
    parent_project_id: UUID,
    storage_backend: str,
    archive_intent_id: UUID,
    archive_storage_key: str,
    archive_size_bytes: int,
    manifest_intent_id: UUID,
    manifest_storage_key: str,
    manifest_size_bytes: int,
    quota_bytes: int,
    total_quota_bytes: int,
) -> tuple[StorageWriteIntent, StorageWriteIntent]:
    """Reserve deterministic project-owned storage identities for one fenced attempt."""

    _ensure_inactive_transaction(session, "Generated project storage reservation")
    if archive_size_bytes <= 0 or manifest_size_bytes <= 0:
        raise ReconstructionGenerationArtifactError("Generated output sizes must be positive.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.reconstruction_mode != ReconstructionMode.RECONSTRUCTION
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
            or not isinstance(checkpoint.checkpoint_data, dict)
            or checkpoint.checkpoint_data.get("parent_project_id") != str(parent_project_id)
        ):
            raise ReconstructionStageTransitionError(
                "Generated storage cannot be reserved for a stale workflow attempt."
            )
        if not await _generation_processing_claim_is_current(
            session, job_id, checkpoint, _STAGE_OPERATIONS[stage]
        ):
            raise ReconstructionStageTransitionError(
                "Generated storage cannot be reserved after the processing lease expires."
            )
        parent = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        expected_project_id = await session.scalar(
            select(ReconstructionProject.project_id).where(
                ReconstructionProject.id == job.reconstruction_project_id
            )
        )
        if (
            parent is None
            or parent.id != expected_project_id
            or parent.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}
        ):
            raise ReconstructionGenerationArtifactError(
                "Generated storage cannot be reserved for an unavailable parent project."
            )
        latest_revision = await _latest_generated_revision(session, job_id)
        expected_revision_id = (
            None
            if stage == ReconstructionStage.GENERATION
            else checkpoint.checkpoint_data.get("generated_revision_id")
        )
        if (str(latest_revision.id) if latest_revision else None) != expected_revision_id:
            raise ReconstructionGenerationArtifactError(
                "A newer generated revision already exists for this reconstruction job."
            )
        existing_intents = list(
            (
                await session.scalars(
                    select(StorageWriteIntent)
                    .where(
                        or_(
                            StorageWriteIntent.id.in_((archive_intent_id, manifest_intent_id)),
                            and_(
                                StorageWriteIntent.backend == storage_backend,
                                StorageWriteIntent.object_kind
                                == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                                StorageWriteIntent.object_key.in_(
                                    (archive_storage_key, manifest_storage_key)
                                ),
                            ),
                        )
                    )
                    .order_by(StorageWriteIntent.id)
                    .with_for_update()
                )
            ).all()
        )
        if existing_intents:
            intents_by_id = {intent.id: intent for intent in existing_intents}
            archive_intent = intents_by_id.get(archive_intent_id)
            manifest_intent = intents_by_id.get(manifest_intent_id)
            if (
                len(existing_intents) != 2
                or archive_intent is None
                or manifest_intent is None
                or archive_intent.project_id != parent_project_id
                or manifest_intent.project_id != parent_project_id
                or archive_intent.reconstruction_job_id != job_id
                or manifest_intent.reconstruction_job_id != job_id
                or archive_intent.object_key != archive_storage_key
                or manifest_intent.object_key != manifest_storage_key
                or archive_intent.state
                not in {
                    StorageWriteIntentState.RESERVED,
                    StorageWriteIntentState.WRITING,
                    StorageWriteIntentState.PUBLISHED,
                }
                or manifest_intent.state
                not in {
                    StorageWriteIntentState.RESERVED,
                    StorageWriteIntentState.WRITING,
                    StorageWriteIntentState.PUBLISHED,
                }
            ):
                raise ReconstructionGenerationArtifactError(
                    "Existing generated storage identities cannot be safely resumed."
                )
            for intent, expected_size in (
                (archive_intent, archive_size_bytes),
                (manifest_intent, manifest_size_bytes),
            ):
                if intent.size_bytes is None or (
                    intent.state == StorageWriteIntentState.RESERVED and intent.size_bytes == 0
                ):
                    intent.size_bytes = expected_size
                elif intent.size_bytes != expected_size:
                    raise ReconstructionGenerationArtifactError(
                        "Existing generated storage size does not match the output."
                    )
            await session.flush()
            await ensure_project_storage_capacity(
                session,
                project_id=parent_project_id,
                additional_bytes=0,
                quota_bytes=quota_bytes,
                total_quota_bytes=total_quota_bytes,
            )
            return archive_intent, manifest_intent

        archive_intent = StorageWriteIntent(
            id=archive_intent_id,
            backend=storage_backend,
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=archive_storage_key,
            size_bytes=archive_size_bytes,
            project_id=parent_project_id,
            reconstruction_job_id=job_id,
            state=StorageWriteIntentState.RESERVED,
        )
        manifest_intent = StorageWriteIntent(
            id=manifest_intent_id,
            backend=storage_backend,
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=manifest_storage_key,
            size_bytes=manifest_size_bytes,
            project_id=parent_project_id,
            reconstruction_job_id=job_id,
            state=StorageWriteIntentState.RESERVED,
        )
        if (
            archive_intent_id in (manifest_intent_id, revision_id)
            or manifest_intent_id == revision_id
            or archive_storage_key == manifest_storage_key
        ):
            raise ReconstructionGenerationArtifactError("Generated storage identities collide.")
        session.add_all((archive_intent, manifest_intent))
        await session.flush()
        await ensure_project_storage_capacity(
            session,
            project_id=parent_project_id,
            additional_bytes=0,
            quota_bytes=quota_bytes,
            total_quota_bytes=total_quota_bytes,
        )
        return archive_intent, manifest_intent


async def transition_generated_project_storage_intent(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    stage: ReconstructionStage = ReconstructionStage.GENERATION,
    parent_project_id: UUID,
    intent_id: UUID,
    state: StorageWriteIntentState,
) -> None:
    """Fence storage publication transitions against both workflow and project deletion."""

    _ensure_inactive_transaction(session, "Generated project storage transition")
    if state not in {StorageWriteIntentState.WRITING, StorageWriteIntentState.PUBLISHED}:
        raise ValueError("Generated storage may transition only to writing or published.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != stage
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "Generated storage publication belongs to a stale workflow attempt."
            )
        if not await _generation_processing_claim_is_current(
            session, job_id, checkpoint, _STAGE_OPERATIONS[stage]
        ):
            raise ReconstructionStageTransitionError(
                "Generated storage publication belongs to an expired processing lease."
            )
        parent = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        if parent is None or parent.status not in {
            ProjectStatus.ACTIVE,
            ProjectStatus.ARCHIVED,
        }:
            raise ReconstructionGenerationArtifactError(
                "Generated storage cannot be written to a deleting parent project."
            )
        intent = await session.scalar(
            select(StorageWriteIntent).where(StorageWriteIntent.id == intent_id).with_for_update()
        )
        if (
            intent is None
            or intent.project_id != parent_project_id
            or intent.reconstruction_job_id != job_id
            or intent.object_kind != StorageWriteIntentObjectKind.PERSISTENT_STORAGE
        ):
            raise ReconstructionGenerationArtifactError(
                "Generated storage intent ownership changed."
            )
        if state == StorageWriteIntentState.WRITING:
            if intent.state == StorageWriteIntentState.RESERVED:
                intent.state = StorageWriteIntentState.WRITING
            elif intent.state not in {
                StorageWriteIntentState.WRITING,
                StorageWriteIntentState.PUBLISHED,
            }:
                raise ReconstructionGenerationArtifactError(
                    "Generated storage intent is no longer writable."
                )
        elif intent.state == StorageWriteIntentState.WRITING:
            intent.state = StorageWriteIntentState.PUBLISHED
        elif intent.state != StorageWriteIntentState.PUBLISHED:
            raise ReconstructionGenerationArtifactError(
                "Generated storage intent cannot be published from its current state."
            )


async def reserve_output_package_storage_intent(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    package_id: UUID,
    parent_project_id: UUID,
    storage_backend: str,
    intent_id: UUID,
    storage_key: str,
    size_bytes: int,
    quota_bytes: int,
    total_quota_bytes: int,
) -> StorageWriteIntent:
    """Reserve one immutable package object for the active package checkpoint."""

    _ensure_inactive_transaction(session, "Output package storage reservation")
    if size_bytes <= 0:
        raise ReconstructionGenerationArtifactError("Output package size must be positive.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PACKAGING)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.PACKAGING
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
            or not isinstance(checkpoint.checkpoint_data, dict)
            or checkpoint.checkpoint_data.get("parent_project_id") != str(parent_project_id)
            or checkpoint.checkpoint_data.get("output_package_id") != str(package_id)
        ):
            raise ReconstructionStageTransitionError(
                "Package storage cannot be reserved for a stale workflow attempt."
            )
        if not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_PACKAGING,
        ):
            raise ReconstructionStageTransitionError(
                "Package storage cannot be reserved after the processing lease expires."
            )
        parent = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        expected_project_id = await session.scalar(
            select(ReconstructionProject.project_id).where(
                ReconstructionProject.id == job.reconstruction_project_id
            )
        )
        if (
            parent is None
            or parent.id != expected_project_id
            or parent.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}
        ):
            raise ReconstructionGenerationArtifactError(
                "Package storage cannot be reserved for an unavailable parent project."
            )
        existing_package = await session.scalar(
            select(OutputPackage.id).where(
                OutputPackage.generated_project_revision_id
                == UUID(str(checkpoint.checkpoint_data["generated_revision_id"]))
            )
        )
        if existing_package is not None:
            raise ReconstructionGenerationArtifactError(
                "An immutable output package already exists for the generated revision."
            )
        existing_intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                or_(
                    StorageWriteIntent.id == intent_id,
                    and_(
                        StorageWriteIntent.backend == storage_backend,
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                        StorageWriteIntent.object_key == storage_key,
                    ),
                )
            )
            .with_for_update()
        )
        if existing_intent is not None:
            if (
                existing_intent.id != intent_id
                or existing_intent.project_id != parent_project_id
                or existing_intent.reconstruction_job_id != job_id
                or existing_intent.object_key != storage_key
                or existing_intent.state
                not in {
                    StorageWriteIntentState.RESERVED,
                    StorageWriteIntentState.WRITING,
                    StorageWriteIntentState.PUBLISHED,
                }
            ):
                raise ReconstructionGenerationArtifactError(
                    "Existing package storage identity cannot be safely resumed."
                )
            if existing_intent.size_bytes is None or (
                existing_intent.state == StorageWriteIntentState.RESERVED
                and existing_intent.size_bytes == 0
            ):
                existing_intent.size_bytes = size_bytes
            elif existing_intent.size_bytes != size_bytes:
                raise ReconstructionGenerationArtifactError(
                    "Existing package storage size does not match the output."
                )
            await session.flush()
            await ensure_project_storage_capacity(
                session,
                project_id=parent_project_id,
                additional_bytes=0,
                quota_bytes=quota_bytes,
                total_quota_bytes=total_quota_bytes,
            )
            return existing_intent
        intent = StorageWriteIntent(
            id=intent_id,
            backend=storage_backend,
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=storage_key,
            size_bytes=size_bytes,
            project_id=parent_project_id,
            reconstruction_job_id=job_id,
            state=StorageWriteIntentState.RESERVED,
        )
        session.add(intent)
        await session.flush()
        await ensure_project_storage_capacity(
            session,
            project_id=parent_project_id,
            additional_bytes=0,
            quota_bytes=quota_bytes,
            total_quota_bytes=total_quota_bytes,
        )
        return intent


async def transition_output_package_storage_intent(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    parent_project_id: UUID,
    intent_id: UUID,
    state: StorageWriteIntentState,
) -> None:
    """Fence output-package storage writes against the package operation lease."""

    _ensure_inactive_transaction(session, "Output package storage transition")
    if state not in {StorageWriteIntentState.WRITING, StorageWriteIntentState.PUBLISHED}:
        raise ValueError("Package storage may transition only to writing or published.")
    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PACKAGING)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.current_stage != ReconstructionStage.PACKAGING
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "Package storage publication belongs to a stale workflow attempt."
            )
        if not await _generation_processing_claim_is_current(
            session,
            job_id,
            checkpoint,
            ProcessingOperationType.RECONSTRUCTION_PACKAGING,
        ):
            raise ReconstructionStageTransitionError(
                "Package storage publication belongs to an expired processing lease."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError("Package checkpoint lineage is malformed.")
        parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
        parent = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        if parent is None or parent.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}:
            raise ReconstructionGenerationArtifactError(
                "Package storage cannot be written to a deleting parent project."
            )
        intent = await session.scalar(
            select(StorageWriteIntent).where(StorageWriteIntent.id == intent_id).with_for_update()
        )
        if (
            intent is None
            or intent.project_id != parent_project_id
            or intent.reconstruction_job_id != job_id
            or intent.object_kind != StorageWriteIntentObjectKind.PERSISTENT_STORAGE
        ):
            raise ReconstructionGenerationArtifactError("Package storage intent ownership changed.")
        if state == StorageWriteIntentState.WRITING:
            if intent.state == StorageWriteIntentState.RESERVED:
                intent.state = StorageWriteIntentState.WRITING
            elif intent.state not in {
                StorageWriteIntentState.WRITING,
                StorageWriteIntentState.PUBLISHED,
            }:
                raise ReconstructionGenerationArtifactError(
                    "Package storage is no longer writable."
                )
        elif intent.state == StorageWriteIntentState.WRITING:
            intent.state = StorageWriteIntentState.PUBLISHED
        elif intent.state != StorageWriteIntentState.PUBLISHED:
            raise ReconstructionGenerationArtifactError("Package storage cannot be published.")


async def finalize_output_package(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    package_id: UUID,
    package_write_intent_id: UUID,
    storage_backend: str,
    package_storage_key: str,
    package_manifest: dict[str, Any],
    package_manifest_sha256: str,
    package_manifest_size_bytes: int,
    package_sha256: str,
    package_size_bytes: int,
    package_version: str,
    outcome: ReconstructionOutcome,
    limitation_codes: list[str],
) -> OutputPackage:
    """Publish the package and mark the reconstruction job terminal atomically."""

    _ensure_inactive_transaction(session, "Output package publication")
    if outcome not in {ReconstructionOutcome.SUCCESS, ReconstructionOutcome.PARTIAL}:
        raise ReconstructionGenerationArtifactError("Output package outcome is not eligible.")
    if (
        re.fullmatch(r"[0-9a-f]{64}", package_manifest_sha256) is None
        or re.fullmatch(r"[0-9a-f]{64}", package_sha256) is None
        or package_manifest_size_bytes <= 0
        or package_size_bytes <= 0
        or not package_version
        or len(package_version) > 64
        or len(limitation_codes) > 100
    ):
        raise ReconstructionGenerationArtifactError("Output package metadata is malformed.")
    try:
        canonical_package_manifest = json.dumps(
            package_manifest,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ReconstructionGenerationArtifactError(
            "Output package manifest is not canonical JSON."
        ) from error
    if (
        len(canonical_package_manifest) != package_manifest_size_bytes
        or hashlib.sha256(canonical_package_manifest).hexdigest() != package_manifest_sha256
    ):
        raise ReconstructionGenerationArtifactError("Output package manifest hash does not match.")

    async with session.begin():
        job = await _locked_job(session, job_id)
        checkpoint = await _checkpoint(session, job_id, ReconstructionStage.PACKAGING)
        if (
            checkpoint is not None
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
            and checkpoint.attempt_count == attempt_number
        ):
            existing = await session.get(OutputPackage, package_id)
            if (
                existing is not None
                and existing.package_sha256 == package_sha256
                and existing.package_manifest_sha256 == package_manifest_sha256
            ):
                return existing
            raise ReconstructionGenerationArtifactError(
                "A completed package stage cannot publish different package content."
            )
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.reconstruction_mode != ReconstructionMode.RECONSTRUCTION
            or job.current_stage != ReconstructionStage.PACKAGING
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
            or not await _generation_processing_claim_is_current(
                session,
                job_id,
                checkpoint,
                ProcessingOperationType.RECONSTRUCTION_PACKAGING,
            )
        ):
            raise ReconstructionStageTransitionError(
                "The output package attempt is stale or no longer active."
            )
        checkpoint_data = checkpoint.checkpoint_data
        if not isinstance(checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError("Package checkpoint lineage is missing.")
        try:
            parent_project_id = UUID(str(checkpoint_data["parent_project_id"]))
            revision_id = UUID(str(checkpoint_data["generated_revision_id"]))
            report_id = UUID(str(checkpoint_data["analysis_report_id"]))
            plan_id = UUID(str(checkpoint_data["reconstruction_plan_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ReconstructionGenerationArtifactError(
                "Package checkpoint lineage is malformed."
            ) from error
        manifest_lineage = package_manifest.get("lineage")
        if not isinstance(manifest_lineage, Mapping):
            raise ReconstructionGenerationArtifactError("Package manifest lineage is malformed.")
        expected_lineage = {
            "parent_project_id": str(parent_project_id),
            "reconstruction_job_id": str(job_id),
            "generated_project_revision_id": str(revision_id),
            "source_manifest_sha256": job.manifest_sha256,
            "analysis_report_id": str(report_id),
            "analysis_report_revision": checkpoint_data.get("analysis_report_revision"),
            "analysis_report_sha256": checkpoint_data.get("analysis_report_sha256"),
            "reconstruction_plan_id": str(plan_id),
            "reconstruction_plan_revision": checkpoint_data.get("reconstruction_plan_revision"),
            "reconstruction_plan_sha256": checkpoint_data.get("reconstruction_plan_sha256"),
            "generated_archive_sha256": checkpoint_data.get("generated_archive_sha256"),
        }
        if any(manifest_lineage.get(key) != expected for key, expected in expected_lineage.items()):
            raise ReconstructionGenerationArtifactError(
                "Output package manifest does not match the pinned workflow lineage."
            )
        if (
            checkpoint_data.get("output_package_id") != str(package_id)
            or checkpoint_data.get("package_attempt_number") != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "Output package identity is not bound to the active packaging attempt."
            )

        revision = await session.get(GeneratedProjectRevision, revision_id)
        validation_checkpoint = await _checkpoint(
            session,
            job_id,
            ReconstructionStage.VALIDATION,
        )
        repair_checkpoint = await _checkpoint(
            session,
            job_id,
            ReconstructionStage.REPAIR,
        )
        if (
            revision is None
            or revision.parent_project_id != parent_project_id
            or revision.reconstruction_job_id != job_id
            or revision.source_manifest_sha256 != job.manifest_sha256
            or revision.analysis_report_id != report_id
            or revision.reconstruction_plan_id != plan_id
            or revision.archive_sha256 != checkpoint_data.get("generated_archive_sha256")
            or validation_checkpoint is None
            or validation_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
            or repair_checkpoint is None
            or repair_checkpoint.status not in _DECIDED_REPAIR_STATUSES
            or outcome.value != checkpoint_data.get("outcome")
            or package_version != _OUTPUT_PACKAGE_VERSION
        ):
            raise ReconstructionGenerationArtifactError(
                "Package eligibility or generated revision lineage changed."
            )
        validation_result_ids = checkpoint_data.get("validation_result_ids")
        mandatory_profile_versions = checkpoint_data.get("mandatory_profile_versions")
        if (
            not isinstance(validation_result_ids, list)
            or not isinstance(mandatory_profile_versions, Mapping)
            or not isinstance(package_manifest.get("validation_evidence"), list)
            or package_manifest.get("package_version") != package_version
            or package_manifest.get("outcome") != outcome.value
            or package_manifest.get("production_readiness_claim") is not False
        ):
            raise ReconstructionGenerationArtifactError("Package validation evidence is missing.")
        package_validation_ids = {
            str(item.get("result_id"))
            for item in package_manifest["validation_evidence"]
            if isinstance(item, Mapping)
        }
        if package_validation_ids != set(validation_result_ids):
            raise ReconstructionGenerationArtifactError(
                "Package validation manifest does not reference the finalized gate results."
            )
        validation_results = list(
            (
                await session.scalars(
                    select(GeneratedProjectValidationResult)
                    .where(
                        GeneratedProjectValidationResult.id.in_(validation_result_ids),
                        GeneratedProjectValidationResult.generated_project_revision_id
                        == revision_id,
                        GeneratedProjectValidationResult.validation_attempt_number
                        == validation_checkpoint.attempt_count,
                    )
                    .order_by(GeneratedProjectValidationResult.profile)
                    .with_for_update()
                )
            ).all()
        )
        if {str(item.id) for item in validation_results} != set(validation_result_ids) or any(
            item.status != ValidationExecutionStatus.SUCCEEDED.value
            or not item.cleanup_succeeded
            or item.exit_code != 0
            or mandatory_profile_versions.get(item.profile) != item.profile_version
            for item in validation_results
        ):
            raise ReconstructionGenerationArtifactError(
                "Package validation evidence is incomplete or unsuccessful."
            )
        parent = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        if parent is None or parent.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}:
            raise ReconstructionGenerationArtifactError(
                "The parent project is no longer available for packaging."
            )
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(StorageWriteIntent.id == package_write_intent_id)
            .with_for_update()
        )
        if (
            intent is None
            or intent.project_id != parent_project_id
            or intent.reconstruction_job_id != job_id
            or intent.backend != storage_backend
            or intent.object_key != package_storage_key
            or intent.object_kind != StorageWriteIntentObjectKind.PERSISTENT_STORAGE
            or intent.state != StorageWriteIntentState.PUBLISHED
        ):
            raise ReconstructionGenerationArtifactError(
                "Output package storage intent is missing or inconsistent."
            )
        existing_package = await session.scalar(
            select(OutputPackage.id)
            .where(OutputPackage.generated_project_revision_id == revision_id)
            .limit(1)
        )
        if existing_package is not None:
            raise ReconstructionGenerationArtifactError(
                "An immutable output package already exists for this generated revision."
            )
        package = OutputPackage(
            id=package_id,
            parent_project_id=parent_project_id,
            reconstruction_job_id=job_id,
            generated_project_revision_id=revision_id,
            source_manifest_sha256=revision.source_manifest_sha256,
            analysis_report_id=revision.analysis_report_id,
            analysis_report_revision=revision.analysis_report_revision,
            analysis_report_sha256=revision.analysis_report_sha256,
            reconstruction_plan_id=revision.reconstruction_plan_id,
            reconstruction_plan_revision=revision.reconstruction_plan_revision,
            reconstruction_plan_sha256=revision.reconstruction_plan_sha256,
            package_version=package_version,
            toolchain_metadata=revision.toolchain_metadata,
            package_manifest=package_manifest,
            package_manifest_sha256=package_manifest_sha256,
            package_manifest_size_bytes=package_manifest_size_bytes,
            package_sha256=package_sha256,
            package_size_bytes=package_size_bytes,
            package_write_intent_id=package_write_intent_id,
            validation_result_ids=sorted(validation_result_ids),
            mandatory_profile_versions=dict(mandatory_profile_versions),
            outcome=outcome,
            limitation_codes=sorted(set(limitation_codes)),
        )
        session.add(package)
        await session.flush()
        checkpoint.checkpoint_data = {
            **checkpoint_data,
            "package_id": str(package.id),
            "package_manifest_sha256": package_manifest_sha256,
            "package_sha256": package_sha256,
            "package_version": package_version,
            "outcome": outcome.value,
        }
        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        checkpoint.finished_at = datetime.now(UTC)
        job.current_stage = None
        return package


async def finalize_generated_project_revision(
    session: AsyncSession,
    *,
    job_id: UUID,
    attempt_number: int,
    revision_id: UUID,
    archive_write_intent_id: UUID,
    manifest_write_intent_id: UUID,
    storage_backend: str,
    archive_storage_key: str,
    manifest_storage_key: str,
    archive_sha256: str,
    archive_size_bytes: int,
    file_manifest: dict[str, Any],
    file_manifest_sha256: str,
    manifest_size_bytes: int,
    generator_version: str,
    outcome: ReconstructionOutcome,
    limitation_codes: list[str],
    repair: GeneratedProjectRepair | None = None,
) -> GeneratedProjectRevision:
    """Publish the immutable revision and complete generation in one fenced transaction.

    With a repair, this publishes the next revision instead. The same transaction records the
    repair and points the running validation at the new revision, so a crash cannot separate them.
    """

    _ensure_inactive_transaction(session, "Generated project publication")
    if outcome not in {ReconstructionOutcome.SUCCESS, ReconstructionOutcome.PARTIAL}:
        raise ReconstructionGenerationArtifactError("Generated project outcome is not publishable.")
    if (
        re.fullmatch(r"[0-9a-f]{64}", archive_sha256) is None
        or re.fullmatch(r"[0-9a-f]{64}", file_manifest_sha256) is None
        or archive_size_bytes <= 0
        or manifest_size_bytes <= 0
        or not generator_version
        or len(generator_version) > 100
        or len(limitation_codes) > 100
        or any(not code or len(code) > 100 for code in limitation_codes)
    ):
        raise ReconstructionGenerationArtifactError("Generated artifact metadata is malformed.")
    try:
        canonical_manifest = json.dumps(
            file_manifest,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ReconstructionGenerationArtifactError(
            "Generated project manifest is not canonical JSON."
        ) from error
    if hashlib.sha256(canonical_manifest).hexdigest() != file_manifest_sha256:
        raise ReconstructionGenerationArtifactError(
            "Generated project manifest hash does not match."
        )

    async with session.begin():
        job = await _locked_job(session, job_id)
        stage = ReconstructionStage.GENERATION if repair is None else ReconstructionStage.VALIDATION
        generation_checkpoint = await _checkpoint(session, job_id, ReconstructionStage.GENERATION)
        checkpoint = await _checkpoint(session, job_id, stage)
        if (
            repair is None
            and checkpoint is not None
            and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
            and checkpoint.attempt_count == attempt_number
        ):
            checkpoint_data = checkpoint.checkpoint_data or {}
            if checkpoint_data.get("revision_id") == str(revision_id):
                existing = await session.get(GeneratedProjectRevision, revision_id)
                if (
                    existing is not None
                    and existing.archive_sha256 == archive_sha256
                    and existing.file_manifest_sha256 == file_manifest_sha256
                ):
                    return existing
            raise ReconstructionGenerationArtifactError(
                "A completed generation stage cannot publish different artifact content."
            )
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.reconstruction_mode != ReconstructionMode.RECONSTRUCTION
            or job.current_stage != stage
            or generation_checkpoint is None
            or checkpoint is None
            or checkpoint.status != ReconstructionCheckpointStatus.RUNNING
            or checkpoint.attempt_count != attempt_number
        ):
            raise ReconstructionStageTransitionError(
                "The generation attempt is stale or no longer active."
            )
        if not await _generation_processing_claim_is_current(
            session, job_id, checkpoint, _STAGE_OPERATIONS[stage]
        ):
            raise ReconstructionStageTransitionError(
                "The processing lease expired before generated revision publication."
            )

        running_checkpoint_data = generation_checkpoint.checkpoint_data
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
        manifest_lineage = file_manifest.get("lineage")
        if not isinstance(manifest_lineage, Mapping):
            raise ReconstructionGenerationArtifactError("Generated project lineage is malformed.")
        expected_lineage = {
            "job_id": str(job.id),
            "parent_project_id": str(parent_project_id),
            "source_manifest_sha256": job.manifest_sha256,
            "analysis_report_id": str(report_id),
            "analysis_report_revision": running_checkpoint_data.get("analysis_report_revision"),
            "analysis_report_sha256": running_checkpoint_data.get("analysis_report_sha256"),
            "reconstruction_plan_id": str(plan_id),
            "reconstruction_plan_revision": running_checkpoint_data.get(
                "reconstruction_plan_revision"
            ),
            "reconstruction_plan_sha256": running_checkpoint_data.get("reconstruction_plan_sha256"),
            "strategy": job.strategy.value,
        }
        if any(manifest_lineage.get(key) != expected for key, expected in expected_lineage.items()):
            raise ReconstructionGenerationArtifactError(
                "The output manifest does not match the pinned workflow lineage."
            )
        if file_manifest.get("generator_version") != generator_version:
            raise ReconstructionGenerationArtifactError(
                "Generator metadata does not match the manifest."
            )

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
        if (
            job.analysis_report_id != report.id
            or job.reconstruction_plan_id != plan.id
            or report.revision != running_checkpoint_data.get("analysis_report_revision")
            or report.content_sha256 != running_checkpoint_data.get("analysis_report_sha256")
            or plan.revision != running_checkpoint_data.get("reconstruction_plan_revision")
            or plan.content_sha256 != running_checkpoint_data.get("reconstruction_plan_sha256")
            or plan.analysis_report_id != report.id
            or plan.strategy != job.strategy
            or plan.source_manifest_sha256 != job.manifest_sha256
        ):
            raise ReconstructionGenerationArtifactError(
                "The job no longer references the exact generation inputs."
            )

        parent_project = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        session_project_id = await session.scalar(
            select(ReconstructionProject.project_id).where(
                ReconstructionProject.id == job.reconstruction_project_id
            )
        )
        if (
            parent_project is None
            or parent_project.id != session_project_id
            or parent_project.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}
        ):
            raise ReconstructionGenerationArtifactError(
                "The parent project is no longer available for generated output."
            )

        intents = list(
            (
                await session.scalars(
                    select(StorageWriteIntent)
                    .where(
                        StorageWriteIntent.id.in_(
                            (archive_write_intent_id, manifest_write_intent_id)
                        )
                    )
                    .order_by(StorageWriteIntent.id)
                    .with_for_update()
                )
            ).all()
        )
        intents_by_id = {intent.id: intent for intent in intents}
        archive_intent = intents_by_id.get(archive_write_intent_id)
        manifest_intent = intents_by_id.get(manifest_write_intent_id)
        if (
            len(intents) != 2
            or archive_intent is None
            or manifest_intent is None
            or archive_intent.id == manifest_intent.id
            or any(
                intent.project_id != parent_project_id
                or intent.reconstruction_job_id != job_id
                or intent.file_asset_id is not None
                or intent.backend != storage_backend
                or intent.object_kind != StorageWriteIntentObjectKind.PERSISTENT_STORAGE
                or intent.state != StorageWriteIntentState.PUBLISHED
                for intent in intents
            )
            or archive_intent.object_key != archive_storage_key
            or manifest_intent.object_key != manifest_storage_key
            or archive_storage_key == manifest_storage_key
        ):
            raise ReconstructionGenerationArtifactError(
                "Generated archive storage intents are missing or inconsistent."
            )

        latest_revision = await _latest_generated_revision(session, job_id)
        validation_data = checkpoint.checkpoint_data or {}
        if repair is None:
            if latest_revision is not None:
                raise ReconstructionGenerationArtifactError(
                    "An immutable generated revision already exists for the initial generation "
                    "stage."
                )
        elif (
            latest_revision is None
            or latest_revision.id != repair.source_revision_id
            or validation_data.get("generated_revision_id") != str(latest_revision.id)
        ):
            raise ReconstructionGenerationArtifactError(
                "A repair must start from the revision that failed its validation."
            )
        repair_number = (
            None if repair is None else await _next_repair_attempt_number(session, job_id)
        )
        if repair_number is not None and repair_number > MAX_REPAIR_ATTEMPTS:
            raise ReconstructionGenerationArtifactError("The repair limit of this job is reached.")
        revision = GeneratedProjectRevision(
            id=revision_id,
            parent_project_id=parent_project_id,
            reconstruction_job_id=job_id,
            revision_number=1 if latest_revision is None else latest_revision.revision_number + 1,
            generation_attempt_number=generation_checkpoint.attempt_count,
            repair_attempt_number=repair_number,
            supersedes_revision_id=None if latest_revision is None else latest_revision.id,
            source_manifest_sha256=job.manifest_sha256,
            analysis_report_id=report.id,
            analysis_report_revision=report.revision,
            analysis_report_sha256=report.content_sha256,
            reconstruction_plan_id=plan.id,
            reconstruction_plan_revision=plan.revision,
            reconstruction_plan_sha256=plan.content_sha256,
            generator_version=generator_version,
            toolchain_metadata=file_manifest.get("toolchain", {}),
            file_manifest=file_manifest,
            file_manifest_sha256=file_manifest_sha256,
            archive_sha256=archive_sha256,
            archive_size_bytes=archive_size_bytes,
            manifest_size_bytes=manifest_size_bytes,
            archive_write_intent_id=archive_write_intent_id,
            manifest_write_intent_id=manifest_write_intent_id,
            outcome=outcome,
            limitation_codes=sorted(set(limitation_codes)),
        )
        session.add(revision)
        await session.flush()
        if repair is not None and repair_number is not None:
            session.add(
                _repair_record(
                    job_id=job_id,
                    parent_project_id=parent_project_id,
                    number=repair_number,
                    status=ReconstructionRepairStatus.APPLIED,
                    repair=repair,
                    resulting_revision_id=revision.id,
                )
            )
            checkpoint.checkpoint_data = {
                **validation_data,
                "generated_revision_id": str(revision.id),
                "generated_revision_number": revision.revision_number,
                "generated_archive_sha256": archive_sha256,
            }
            return revision
        checkpoint.checkpoint_data = {
            **running_checkpoint_data,
            "attempt_number": attempt_number,
            "revision_id": str(revision.id),
            "revision_number": revision.revision_number,
            "archive_sha256": archive_sha256,
            "file_manifest_sha256": file_manifest_sha256,
            "generation_outcome": outcome.value,
            "generator_version": generator_version,
        }
        checkpoint.status = ReconstructionCheckpointStatus.SUCCEEDED
        checkpoint.finished_at = datetime.now(UTC)
        job.current_stage = None
        return revision


async def complete_analysis_only_job(
    session: AsyncSession,
    job_id: UUID,
    processing_claim: ProcessingClaim | None = None,
) -> ReconstructionJob:
    _ensure_inactive_transaction(session, "Analysis-only completion")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.reconstruction_mode != ReconstructionMode.ANALYSIS_ONLY
            or job.current_stage is not None
        ):
            raise ReconstructionJobTransitionError("Only a running analysis-only job can complete.")
        analysis_operation: ProcessingOperation | None = None
        if processing_claim is not None:
            if (
                processing_claim.operation_type
                != ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value
                or processing_claim.file_asset_id is not None
                or processing_claim.project_id is None
                or processing_claim.reconstruction_job_id != job_id
            ):
                raise ReconstructionJobTransitionError(
                    "Analysis-only completion requires a matching analysis processing claim."
                )
            parent_project_id = await session.scalar(
                select(ReconstructionProject.project_id).where(
                    ReconstructionProject.id == job.reconstruction_project_id
                )
            )
            analysis_operation = await session.scalar(
                select(ProcessingOperation)
                .where(
                    ProcessingOperation.id == processing_claim.operation_id,
                    ProcessingOperation.project_id == processing_claim.project_id,
                    ProcessingOperation.project_id == parent_project_id,
                    ProcessingOperation.reconstruction_job_id == job_id,
                    ProcessingOperation.file_asset_id.is_(None),
                    ProcessingOperation.operation_type
                    == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                    ProcessingOperation.lease_generation == processing_claim.lease_generation,
                    ProcessingOperation.lease_owner == processing_claim.lease_owner,
                    ProcessingOperation.lease_expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            )
            if analysis_operation is None:
                raise ReconstructionStageTransitionError(
                    "The analysis-only processing lease is no longer current."
                )
        checkpoints = (
            await session.scalars(
                select(ReconstructionStageCheckpoint)
                .where(ReconstructionStageCheckpoint.reconstruction_job_id == job_id)
                .with_for_update()
            )
        ).all()
        if any(
            checkpoint.status == ReconstructionCheckpointStatus.RUNNING
            or checkpoint.stage not in _ANALYSIS_STAGES
            for checkpoint in checkpoints
        ):
            raise ReconstructionJobTransitionError(
                "Analysis-only cannot complete with a running or prohibited checkpoint."
            )
        analysis_statuses = {checkpoint.stage: checkpoint.status for checkpoint in checkpoints}
        if any(
            analysis_statuses.get(stage) != ReconstructionCheckpointStatus.SUCCEEDED
            for stage in _STAGE_ORDER[:4]
        ):
            raise ReconstructionJobTransitionError(
                "Analysis-only requires all analysis stages to succeed."
            )
        report = await session.scalar(
            select(AnalysisReport)
            .where(AnalysisReport.reconstruction_job_id == job_id)
            .order_by(AnalysisReport.revision.desc())
            .limit(1)
        )
        plan = await session.scalar(
            select(ReconstructionPlan)
            .where(ReconstructionPlan.reconstruction_job_id == job_id)
            .order_by(ReconstructionPlan.revision.desc())
            .limit(1)
        )
        if (
            report is None
            or plan is None
            or report.revision <= 1
            or job.analysis_report_id != report.id
            or job.reconstruction_plan_id != plan.id
            or report.source_manifest_sha256 != job.manifest_sha256
            or plan.source_manifest_sha256 != job.manifest_sha256
            or plan.analysis_report_id != report.id
            or plan.analysis_report_revision != report.revision
            or plan.analysis_report_sha256 != report.content_sha256
            or plan.strategy != job.strategy
        ):
            raise ReconstructionAnalysisArtifactError(
                "Analysis-only requires a plan linked to the exact enriched report."
            )
        await get_analysis_report_revision(
            session,
            job_id=job_id,
            report_id=report.id,
            content_sha256=report.content_sha256,
        )
        try:
            plan_sha256 = canonical_artifact_sha256(
                plan.payload,
                payload_schema_version=plan.payload_schema_version,
                canonicalization_version=plan.canonicalization_version,
            )
        except ValueError as error:
            raise ReconstructionAnalysisArtifactError(
                "The persisted reconstruction plan cannot be canonically verified."
            ) from error
        if plan_sha256 != plan.content_sha256:
            raise ReconstructionAnalysisArtifactError(
                "The persisted reconstruction plan hash is invalid."
            )
        for artifact_id, artifact_job_id in (
            (GeneratedProjectRevision.id, GeneratedProjectRevision.reconstruction_job_id),
            (
                GeneratedProjectValidationResult.id,
                GeneratedProjectValidationResult.reconstruction_job_id,
            ),
            (ReconstructionRepairAttempt.id, ReconstructionRepairAttempt.reconstruction_job_id),
            (OutputPackage.id, OutputPackage.reconstruction_job_id),
        ):
            if (
                await session.scalar(select(artifact_id).where(artifact_job_id == job_id).limit(1))
                is not None
            ):
                raise ReconstructionAnalysisArtifactError(
                    "Analysis-only cannot complete with generated, validated, repaired, "
                    "or packaged output."
                )
        job.status = ReconstructionJobStatus.SUCCEEDED
        job.outcome = ReconstructionOutcome.ANALYSIS_ONLY
        job.current_stage = None
        if analysis_operation is not None:
            analysis_operation.status = ProcessingOperationStatus.COMPLETED
            analysis_operation.lease_owner = None
            analysis_operation.lease_expires_at = None
            analysis_operation.next_attempt_at = None
            analysis_operation.last_error_code = None
            analysis_operation.last_error = None
            analysis_operation.last_attempt_finished_at = func.clock_timestamp()
    return job


async def _close_running_checkpoints(
    session: AsyncSession,
    job_id: UUID,
    *,
    terminal_status: ReconstructionCheckpointStatus,
    error_code: str,
    error: str,
) -> None:
    checkpoints = (
        await session.scalars(
            select(ReconstructionStageCheckpoint)
            .where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                ReconstructionStageCheckpoint.status == ReconstructionCheckpointStatus.RUNNING,
            )
            .with_for_update()
        )
    ).all()
    now = datetime.now(UTC)
    for checkpoint in checkpoints:
        if terminal_status == ReconstructionCheckpointStatus.FAILED:
            session.add(
                ReconstructionStageAttempt(
                    reconstruction_job_id=job_id,
                    stage=checkpoint.stage,
                    attempt_number=checkpoint.attempt_count,
                    error_code=error_code,
                    error=error,
                    failed_at=now,
                )
            )
        checkpoint.status = terminal_status
        checkpoint.finished_at = now
        checkpoint.last_error_code = error_code
        checkpoint.last_error = error


async def close_reconstruction_processing_operations(
    session: AsyncSession,
    job_id: UUID,
    *,
    error_code: str,
    error: str,
) -> None:
    """Cancel outstanding operations and fence any worker lease for a terminal job."""

    operations = (
        await session.scalars(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.reconstruction_job_id == job_id,
                ProcessingOperation.status.in_(
                    {
                        ProcessingOperationStatus.PENDING,
                        ProcessingOperationStatus.PROCESSING,
                        ProcessingOperationStatus.RETRY_WAIT,
                    }
                ),
            )
            .with_for_update()
        )
    ).all()
    for operation in operations:
        if operation.status == ProcessingOperationStatus.PROCESSING:
            operation.lease_generation += 1
        operation.status = ProcessingOperationStatus.CANCELLED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = error_code[:100]
        operation.last_error = error[:2000]
        operation.last_attempt_finished_at = func.clock_timestamp()


async def fail_reconstruction_job(session: AsyncSession, job_id: UUID) -> ReconstructionJob:
    _ensure_inactive_transaction(session, "Reconstruction job failure")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status not in {ReconstructionJobStatus.QUEUED, ReconstructionJobStatus.RUNNING}:
            raise ReconstructionJobTransitionError("Only queued or running jobs can fail.")
        await _close_running_checkpoints(
            session,
            job_id,
            terminal_status=ReconstructionCheckpointStatus.FAILED,
            error_code="JOB_FAILED",
            error="Parent reconstruction job failed.",
        )
        await close_reconstruction_processing_operations(
            session,
            job_id,
            error_code="RECONSTRUCTION_JOB_FAILED",
            error="Parent reconstruction job failed.",
        )
        job.status = ReconstructionJobStatus.FAILED
        job.outcome = ReconstructionOutcome.FAILURE
        job.current_stage = None
    return job


async def cancel_reconstruction_job(session: AsyncSession, job_id: UUID) -> ReconstructionJob:
    _ensure_inactive_transaction(session, "Reconstruction job cancellation")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if job.status not in {ReconstructionJobStatus.QUEUED, ReconstructionJobStatus.RUNNING}:
            raise ReconstructionJobTransitionError("Only queued or running jobs can be canceled.")
        await _close_running_checkpoints(
            session,
            job_id,
            terminal_status=ReconstructionCheckpointStatus.SKIPPED,
            error_code="JOB_CANCELED",
            error="Parent reconstruction job was canceled.",
        )
        await close_reconstruction_processing_operations(
            session,
            job_id,
            error_code="RECONSTRUCTION_JOB_CANCELED",
            error="Parent reconstruction job was canceled.",
        )
        job.status = ReconstructionJobStatus.CANCELED
        job.outcome = ReconstructionOutcome.CANCELED
        job.current_stage = None
    return job


async def run_generated_project_validation_gates(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    operation_id: UUID,
    lease_generation: int,
    lease_owner: str,
    settings: Any | None = None,
    client: Any | None = None,
    max_attempts: int = 3,
) -> bool:
    """Run every mandatory gate in one durable checkpoint, and again after each allowed repair."""

    from backend.app.services.reconstruction_repair import repair_generated_project
    from backend.app.services.reconstruction_validation import (
        ReconstructionValidationIncompleteError,
        ReconstructionValidationInputError,
        ReconstructionValidationUnavailableError,
        execute_generated_project_validation,
    )
    from backend.app.validation.client import ValidationBrokerClientError

    async with session_factory() as session:
        checkpoint = await begin_reconstruction_stage(
            session,
            job_id=job_id,
            stage=ReconstructionStage.VALIDATION,
            max_attempts=max_attempts,
            generated_gates=True,
        )
    if checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED:
        return True
    async with session_factory() as session:
        checkpoint = await bind_reconstruction_validation_processing_claim(
            session,
            job_id=job_id,
            operation_id=operation_id,
            lease_generation=lease_generation,
            lease_owner=lease_owner,
        )
    attempt_number = checkpoint.attempt_count
    profiles = (
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    )

    async def run_gates() -> bool:
        async with session_factory() as session:
            current = await _checkpoint(session, job_id, ReconstructionStage.VALIDATION)
        if current is None or not isinstance(current.checkpoint_data, dict):
            raise ReconstructionGenerationArtifactError(
                "Generated validation checkpoint lineage is malformed."
            )
        revision_id = UUID(str(current.checkpoint_data["generated_revision_id"]))
        passed = True
        for profile in profiles:
            async with session_factory() as session:
                result = await execute_generated_project_validation(
                    session,
                    job_id=job_id,
                    revision_id=revision_id,
                    profile=profile,
                    settings=settings,
                    client=client,
                )
            async with session_factory() as session:
                await persist_generated_project_validation_result(
                    session,
                    job_id=job_id,
                    attempt_number=attempt_number,
                    result=result,
                )
            if result.exit_code is None or not result.cleanup_succeeded:
                raise ReconstructionValidationIncompleteError(
                    "Isolated generated validation did not complete with verified cleanup."
                )
            passed = passed and result.status == ValidationExecutionStatus.SUCCEEDED
        return passed

    try:
        while not await run_gates():
            if not await repair_generated_project(
                session_factory,
                job_id=job_id,
                attempt_number=attempt_number,
                settings=settings or get_settings(),
            ):
                break
        async with session_factory() as session:
            succeeded = await finalize_generated_project_validation(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
            )
        if not succeeded:
            raise ReconstructionValidationExecutionError(
                "A mandatory generated-project validation gate failed."
            )
        return True
    except Exception as error:
        error_code = "GENERATED_VALIDATION_FAILED"
        message = "Mandatory generated-project validation failed; output was not approved."
        if isinstance(error, ReconstructionValidationInputError):
            error_code, message = "GENERATED_VALIDATION_INPUT_INVALID", str(error)
        elif isinstance(error, ReconstructionValidationIncompleteError):
            error_code = "GENERATED_VALIDATION_INCOMPLETE"
            message = (
                "An isolated check stopped before it finished, for example at its time or memory "
                "limit, so the output was not approved."
            )
        elif isinstance(
            error, (ReconstructionValidationUnavailableError, ValidationBrokerClientError)
        ):
            error_code = "GENERATED_VALIDATION_BROKER_UNAVAILABLE"
            message = (
                "The isolated validation service did not complete the checks, so the output was "
                "not approved. This is a problem with the service, not with your files. An "
                "administrator must check that the validation broker is running."
            )
        async with session_factory() as session:
            try:
                failed_checkpoint = await fail_reconstruction_stage(
                    session,
                    job_id=job_id,
                    stage=ReconstructionStage.VALIDATION,
                    attempt_number=attempt_number,
                    error_code=error_code,
                    error=message,
                )
                if (
                    isinstance(error, ReconstructionValidationInputError)
                    or failed_checkpoint.attempt_count >= failed_checkpoint.max_attempts
                ):
                    await fail_reconstruction_job_after_stage(
                        session,
                        job_id=job_id,
                        stage=ReconstructionStage.VALIDATION,
                        attempt_number=attempt_number,
                        permanent=True,
                    )
            except ReconstructionStageTransitionError:
                pass
        raise
