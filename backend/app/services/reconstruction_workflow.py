from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProjectStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionStage,
    ReconstructionStrategy,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionPlan,
    ReconstructionProject,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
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


class ReconstructionAnalysisArtifactError(ReconstructionWorkflowError):
    """Analysis-only completion is missing consistent report/plan evidence."""


class ReconstructionValidationExecutionError(ReconstructionWorkflowError):
    """An isolated validation attempt returned a sanitized non-success outcome."""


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
        )
        session.add(job)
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
        await session.flush()
    return job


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
        elif stage == ReconstructionStage.VALIDATION:
            if not isinstance(validation_profile, ValidationProfile):
                raise ReconstructionStageTransitionError(
                    "Validation requires a fixed server-defined profile."
                )
            stage_input_data = {
                "source_kind": "registered_uploads",
                "profile": validation_profile.value,
                "source_manifest_sha256": job.manifest_sha256,
            }
        elif validation_profile is not None:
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
                        ReconstructionStageCheckpoint.status
                        == ReconstructionCheckpointStatus.SUCCEEDED,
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
                if stage == ReconstructionStage.VALIDATION:
                    inputs_match = all(
                        checkpoint_data.get(key) == value for key, value in stage_input_data.items()
                    )
                else:
                    inputs_match = checkpoint_data == stage_input_data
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
            stage == ReconstructionStage.PLANNING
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
        else:
            raise ReconstructionStageTransitionError(
                "Only the next stage in lifecycle order or a failed stage can be started."
            )
        job.current_stage = stage
        await session.flush()
    return checkpoint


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
        if checkpoint.checkpoint_data != expected_checkpoint_data:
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
        expected_checkpoint_data = {
            "analysis_report_id": str(analysis_report_id),
            "analysis_report_sha256": analysis_report_sha256,
            "source_manifest_sha256": job.manifest_sha256,
            "strategy": job.strategy.value,
        }
        if checkpoint.checkpoint_data != expected_checkpoint_data:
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
    return plan


async def run_reconstruction_planning(
    session: AsyncSession,
    *,
    job_id: UUID,
    max_attempts: int = 3,
) -> ReconstructionPlan:
    """Plan from the checkpoint-pinned enriched report and persist atomically."""
    _ensure_inactive_transaction(session, "Reconstruction planning")
    checkpoint = await begin_reconstruction_stage(
        session,
        job_id=job_id,
        stage=ReconstructionStage.PLANNING,
        max_attempts=max_attempts,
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


async def complete_analysis_only_job(session: AsyncSession, job_id: UUID) -> ReconstructionJob:
    _ensure_inactive_transaction(session, "Analysis-only completion")
    async with session.begin():
        job = await _locked_job(session, job_id)
        if (
            job.status != ReconstructionJobStatus.RUNNING
            or job.reconstruction_mode != ReconstructionMode.ANALYSIS_ONLY
            or job.current_stage is not None
        ):
            raise ReconstructionJobTransitionError("Only a running analysis-only job can complete.")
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
        job.status = ReconstructionJobStatus.SUCCEEDED
        job.outcome = ReconstructionOutcome.ANALYSIS_ONLY
        job.current_stage = None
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
        job.status = ReconstructionJobStatus.CANCELED
        job.outcome = ReconstructionOutcome.CANCELED
        job.current_stage = None
    return job
