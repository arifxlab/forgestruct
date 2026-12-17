from __future__ import annotations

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
        select(ReconstructionJob).where(ReconstructionJob.id == job_id).with_for_update()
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
            checkpoint.status = ReconstructionCheckpointStatus.RUNNING
            checkpoint.attempt_count += 1
            checkpoint.started_at = now
            checkpoint.finished_at = None
            checkpoint.last_error_code = None
            checkpoint.last_error = None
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
        )
        session.add(report)
        await session.flush()
        plan = ReconstructionPlan(
            reconstruction_job_id=job_id,
            analysis_report_id=report.id,
            revision=1,
            source_manifest_sha256=job.manifest_sha256,
            payload=plan_payload,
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
        )
        session.add(report)
        await session.flush()
        job.analysis_report_id = report.id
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
            select(AnalysisReport).where(
                AnalysisReport.reconstruction_job_id == job_id, AnalysisReport.revision == 1
            )
        )
        plan = await session.scalar(
            select(ReconstructionPlan).where(
                ReconstructionPlan.reconstruction_job_id == job_id, ReconstructionPlan.revision == 1
            )
        )
        if (
            report is None
            or plan is None
            or job.analysis_report_id != report.id
            or job.reconstruction_plan_id != plan.id
            or report.source_manifest_sha256 != job.manifest_sha256
            or plan.source_manifest_sha256 != job.manifest_sha256
            or plan.analysis_report_id != report.id
        ):
            raise ReconstructionAnalysisArtifactError(
                "Analysis-only requires a matching persisted report and plan."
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
