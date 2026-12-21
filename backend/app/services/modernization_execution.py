from __future__ import annotations

import asyncio
import hashlib
import io
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid5
from zipfile import BadZipFile, ZipFile

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.models.enums import (
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    ModernizationPlan,
    ModernizationRun,
    ReconstructionJob,
    ReconstructionPlan,
)
from backend.app.services.modernization_analysis import (
    MODERNIZATION_ANALYSIS_SCHEMA_VERSION,
    MODERNIZATION_ANALYZER_VERSION,
    analyze_generated_project_files,
    build_analysis_only_plan,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation import (
    MANIFEST_PATH,
    ReconstructionGenerationError,
)
from backend.app.services.reconstruction_generation_service import (
    load_generated_project_archive,
)
from backend.app.services.reconstruction_workflow import ReconstructionGenerationArtifactError


class ModernizationExecutionError(RuntimeError):
    """Base error for modernization worker execution."""


class ModernizationExecutionLeaseLostError(ModernizationExecutionError):
    """The modernization operation is no longer owned by this worker attempt."""


class ModernizationExecutionIntegrityError(ModernizationExecutionError):
    """Pinned modernization inputs or generated archive integrity no longer match."""


@dataclass(frozen=True, slots=True)
class ModernizationAnalysisOutput:
    run_id: UUID
    project_id: UUID
    job_id: UUID
    input_revision_id: UUID
    input_archive_sha256: str
    input_file_manifest_sha256: str
    report_id: UUID
    report_sha256: str
    plan_id: UUID
    plan_sha256: str
    analysis_payload: dict[str, Any]
    analysis_sha256: str
    plan_payload: dict[str, Any]
    content_sha256: str


def _read_archive_files(archive_bytes: bytes) -> dict[str, bytes]:
    try:
        with ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            return {
                member.filename: archive.read(member)
                for member in archive.infolist()
                if member.filename != MANIFEST_PATH
            }
    except (BadZipFile, OSError, RuntimeError) as error:
        raise ModernizationExecutionIntegrityError(
            "The verified generated archive could not be read for analysis."
        ) from error


async def analyze_modernization_claim(
    session_factory: async_sessionmaker[AsyncSession],
    claim: ProcessingClaim,
    *,
    settings: Settings,
) -> ModernizationAnalysisOutput:
    if (
        claim.operation_type != ProcessingOperationType.MODERNIZATION_ANALYSIS.value
        or claim.modernization_run_id is None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
        or claim.file_asset_id is not None
    ):
        raise ValueError("A modernization claim must identify its project, job, and child run.")

    async with session_factory() as session:
        run = await session.scalar(
            select(ModernizationRun).where(
                ModernizationRun.id == claim.modernization_run_id,
                ModernizationRun.parent_project_id == claim.project_id,
                ModernizationRun.reconstruction_job_id == claim.reconstruction_job_id,
                ModernizationRun.status == ModernizationRunStatus.RUNNING,
                ModernizationRun.attempt_count == claim.attempt_count,
            )
        )
        if run is None:
            raise ModernizationExecutionLeaseLostError(
                "The modernization run is no longer active for this claim."
            )
        revision_id = run.input_revision_id
        expected = {
            "archive_sha256": run.input_archive_sha256,
            "file_manifest_sha256": run.input_file_manifest_sha256,
            "source_manifest_sha256": run.source_manifest_sha256,
            "report_id": run.analysis_report_id,
            "report_sha256": run.analysis_report_sha256,
            "plan_id": run.reconstruction_plan_id,
            "plan_sha256": run.reconstruction_plan_sha256,
        }
        report = await session.get(AnalysisReport, run.analysis_report_id)
        source_plan = await session.get(ReconstructionPlan, run.reconstruction_plan_id)
        job = await session.get(ReconstructionJob, run.reconstruction_job_id)
        if (
            report is None
            or source_plan is None
            or job is None
            or report.reconstruction_job_id != run.reconstruction_job_id
            or report.revision != run.analysis_report_revision
            or report.content_sha256 != run.analysis_report_sha256
            or source_plan.reconstruction_job_id != run.reconstruction_job_id
            or source_plan.revision != run.reconstruction_plan_revision
            or source_plan.content_sha256 != run.reconstruction_plan_sha256
            or job.manifest_sha256 != run.source_manifest_sha256
        ):
            raise ModernizationExecutionIntegrityError(
                "The pinned modernization source evidence lineage no longer matches."
            )
        try:
            report_digest = canonical_artifact_sha256(
                report.payload,
                payload_schema_version=report.payload_schema_version,
                canonicalization_version=report.canonicalization_version,
            )
            plan_digest = canonical_artifact_sha256(
                source_plan.payload,
                payload_schema_version=source_plan.payload_schema_version,
                canonicalization_version=source_plan.canonicalization_version,
            )
        except (TypeError, ValueError) as error:
            raise ModernizationExecutionIntegrityError(
                "Pinned source evidence is not canonically hashable."
            ) from error
        if (
            report_digest != run.analysis_report_sha256
            or plan_digest != run.reconstruction_plan_sha256
        ):
            raise ModernizationExecutionIntegrityError(
                "Pinned source evidence failed its canonical hash check."
            )
        report_payload = report.payload

    try:
        revision, archive_bytes = await load_generated_project_archive(
            session_factory,
            revision_id,
            settings=settings,
        )
    except (ReconstructionGenerationArtifactError, ReconstructionGenerationError) as error:
        raise ModernizationExecutionIntegrityError(
            "The published generated archive failed integrity verification."
        ) from error
    if (
        revision.id != revision_id
        or revision.reconstruction_job_id != claim.reconstruction_job_id
        or revision.parent_project_id != claim.project_id
        or revision.archive_sha256 != expected["archive_sha256"]
        or revision.file_manifest_sha256 != expected["file_manifest_sha256"]
        or revision.source_manifest_sha256 != expected["source_manifest_sha256"]
        or revision.analysis_report_id != expected["report_id"]
        or revision.analysis_report_sha256 != expected["report_sha256"]
        or revision.reconstruction_plan_id != expected["plan_id"]
        or revision.reconstruction_plan_sha256 != expected["plan_sha256"]
        or hashlib.sha256(archive_bytes).hexdigest() != expected["archive_sha256"]
    ):
        raise ModernizationExecutionIntegrityError(
            "The loaded generated revision differs from the run's immutable input."
        )

    files = await asyncio.to_thread(_read_archive_files, archive_bytes)
    analysis = await asyncio.to_thread(analyze_generated_project_files, files)
    analysis_payload = analysis.payload
    lineage = {
        "modernization_run_id": str(claim.modernization_run_id),
        "project_id": str(claim.project_id),
        "job_id": str(claim.reconstruction_job_id),
        "input_revision_id": str(revision.id),
        "input_archive_sha256": revision.archive_sha256,
        "input_file_manifest_sha256": revision.file_manifest_sha256,
        "source_manifest_sha256": revision.source_manifest_sha256,
        "analysis_report_id": str(expected["report_id"]),
        "analysis_report_sha256": expected["report_sha256"],
        "reconstruction_plan_id": str(expected["plan_id"]),
        "reconstruction_plan_sha256": expected["plan_sha256"],
    }
    plan_payload = build_analysis_only_plan(
        analysis_payload,
        lineage=lineage,
        analysis_sha256=analysis.content_sha256,
        source_report_payload=report_payload,
    )
    persisted_payload: dict[str, Any] = {
        "schema_version": MODERNIZATION_ANALYSIS_SCHEMA_VERSION,
        "analyzer_version": MODERNIZATION_ANALYZER_VERSION,
        "analysis": analysis_payload,
        "plan": plan_payload,
    }
    content_sha256 = canonical_artifact_sha256(
        persisted_payload,
        payload_schema_version=MODERNIZATION_ANALYSIS_SCHEMA_VERSION,
        canonicalization_version=1,
    )
    return ModernizationAnalysisOutput(
        run_id=claim.modernization_run_id,
        project_id=claim.project_id,
        job_id=claim.reconstruction_job_id,
        input_revision_id=revision.id,
        input_archive_sha256=revision.archive_sha256,
        input_file_manifest_sha256=revision.file_manifest_sha256,
        report_id=UUID(str(expected["report_id"])),
        report_sha256=str(expected["report_sha256"]),
        plan_id=UUID(str(expected["plan_id"])),
        plan_sha256=str(expected["plan_sha256"]),
        analysis_payload=analysis_payload,
        analysis_sha256=analysis.content_sha256,
        plan_payload=persisted_payload,
        content_sha256=content_sha256,
    )


async def complete_modernization_analysis(
    session: AsyncSession,
    claim: ProcessingClaim,
    output: ModernizationAnalysisOutput,
) -> ModernizationPlan:
    """Publish an analysis plan after locking project, run, then operation."""

    if session.in_transaction():
        raise RuntimeError("Modernization completion requires ownership of the transaction.")
    if (
        claim.operation_type != ProcessingOperationType.MODERNIZATION_ANALYSIS.value
        or claim.modernization_run_id != output.run_id
        or claim.project_id != output.project_id
        or claim.reconstruction_job_id != output.job_id
    ):
        raise ValueError("Modernization completion output does not match the processing claim.")

    plan_id = uuid5(output.run_id, f"modernization-plan-v1:{output.content_sha256}")
    async with session.begin():
        project = await session.scalar(
            select(Project)
            .where(Project.id == output.project_id, Project.status == ProjectStatus.ACTIVE)
            .with_for_update()
        )
        run = await session.scalar(
            select(ModernizationRun)
            .where(
                ModernizationRun.id == output.run_id,
                ModernizationRun.parent_project_id == output.project_id,
                ModernizationRun.reconstruction_job_id == output.job_id,
                ModernizationRun.input_revision_id == output.input_revision_id,
                ModernizationRun.input_archive_sha256 == output.input_archive_sha256,
                ModernizationRun.input_file_manifest_sha256 == output.input_file_manifest_sha256,
                ModernizationRun.analysis_report_id == output.report_id,
                ModernizationRun.analysis_report_sha256 == output.report_sha256,
                ModernizationRun.reconstruction_plan_id == output.plan_id,
                ModernizationRun.reconstruction_plan_sha256 == output.plan_sha256,
                ModernizationRun.status == ModernizationRunStatus.RUNNING,
                ModernizationRun.attempt_count == claim.attempt_count,
            )
            .with_for_update()
        )
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.project_id == output.project_id,
                ProcessingOperation.reconstruction_job_id == output.job_id,
                ProcessingOperation.modernization_run_id == output.run_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.MODERNIZATION_ANALYSIS,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if project is None or run is None or operation is None:
            from backend.app.services.processing_operation_completion import (
                ProcessingCompletionLeaseLostError,
            )

            raise ProcessingCompletionLeaseLostError(
                "The modernization run or processing lease is no longer current."
            )

        existing_plan = await session.scalar(
            select(ModernizationPlan).where(
                ModernizationPlan.modernization_run_id == output.run_id,
                ModernizationPlan.revision == 1,
            )
        )
        if existing_plan is not None:
            if existing_plan.content_sha256 != output.content_sha256:
                raise ModernizationExecutionIntegrityError(
                    "A different immutable plan already exists for this run."
                )
            plan = existing_plan
        else:
            plan = ModernizationPlan(
                id=plan_id,
                modernization_run_id=output.run_id,
                revision=1,
                payload=output.plan_payload,
                content_sha256=output.content_sha256,
                payload_schema_version=MODERNIZATION_ANALYSIS_SCHEMA_VERSION,
                canonicalization_version=1,
                analyzer_version=MODERNIZATION_ANALYZER_VERSION,
            )
            session.add(plan)
            await session.flush()

        run.status = ModernizationRunStatus.SUCCEEDED
        run.outcome = ModernizationOutcome.ANALYSIS_ONLY
        run.last_error_code = None
        run.last_error = None
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()
        await session.flush()
        return plan
