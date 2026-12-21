from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionJobStatus,
    ReconstructionOutcome,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ModernizationRun,
    ReconstructionJob,
    ReconstructionPlan,
    ReconstructionProject,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256

REQUIRED_BASELINE_PROFILES = frozenset(
    {
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    }
)


class ModernizationAdmissionError(RuntimeError):
    """Base class for guarded modernization-run admission failures."""


class ModernizationProjectNotFoundError(ModernizationAdmissionError):
    """The parent project is unavailable for modernization admission."""


class ModernizationBaselineNotFoundError(ModernizationAdmissionError):
    """The requested reconstruction baseline does not belong to this project."""


class ModernizationBaselineNotEligibleError(ModernizationAdmissionError):
    """The selected baseline does not meet immutable lineage and validation gates."""


class ModernizationAcknowledgementError(ModernizationAdmissionError):
    """The partial-baseline limitations were not explicitly acknowledged."""


class ModernizationRunNotCancelableError(ModernizationAdmissionError):
    """The requested modernization run is terminal or has inconsistent operation state."""


async def admit_modernization_run(
    session: AsyncSession,
    *,
    parent_project_id: UUID,
    reconstruction_job_id: UUID,
    input_revision_id: UUID,
    created_by_user_id: UUID,
    acknowledge_partial_baseline: bool = False,
    acknowledged_limitation_codes: list[str] | None = None,
) -> ModernizationRun:
    """Persist a child analysis operation against one validated immutable revision."""

    if session.in_transaction():
        raise ModernizationAdmissionError(
            "Modernization admission requires ownership of the session transaction."
        )
    supplied_codes = acknowledged_limitation_codes or []

    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        if project is None or project.status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
            raise ModernizationProjectNotFoundError("The parent project is not available.")
        if project.status != ProjectStatus.ACTIVE:
            raise ModernizationBaselineNotEligibleError(
                "Archived projects cannot start a modernization run."
            )

        job = await session.scalar(
            select(ReconstructionJob)
            .join(
                ReconstructionProject,
                ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
            )
            .where(
                ReconstructionJob.id == reconstruction_job_id,
                ReconstructionProject.project_id == parent_project_id,
            )
            .with_for_update(of=ReconstructionJob)
        )
        if job is None:
            raise ModernizationBaselineNotFoundError("The reconstruction job was not found.")
        if job.status != ReconstructionJobStatus.SUCCEEDED or job.outcome not in {
            ReconstructionOutcome.SUCCESS,
            ReconstructionOutcome.PARTIAL,
        }:
            raise ModernizationBaselineNotEligibleError(
                "Only a successfully completed reconstruction job can be modernized."
            )

        session_record = await session.scalar(
            select(ReconstructionProject).where(
                ReconstructionProject.id == job.reconstruction_project_id,
                ReconstructionProject.project_id == parent_project_id,
            )
        )
        revision = await session.scalar(
            select(GeneratedProjectRevision).where(
                GeneratedProjectRevision.id == input_revision_id,
                GeneratedProjectRevision.reconstruction_job_id == reconstruction_job_id,
                GeneratedProjectRevision.parent_project_id == parent_project_id,
            )
        )
        if session_record is None or revision is None:
            raise ModernizationBaselineNotFoundError("The generated revision was not found.")

        report = await session.scalar(
            select(AnalysisReport).where(
                AnalysisReport.id == revision.analysis_report_id,
                AnalysisReport.reconstruction_job_id == reconstruction_job_id,
                AnalysisReport.revision == revision.analysis_report_revision,
                AnalysisReport.content_sha256 == revision.analysis_report_sha256,
            )
        )
        plan = await session.scalar(
            select(ReconstructionPlan).where(
                ReconstructionPlan.id == revision.reconstruction_plan_id,
                ReconstructionPlan.reconstruction_job_id == reconstruction_job_id,
                ReconstructionPlan.revision == revision.reconstruction_plan_revision,
                ReconstructionPlan.content_sha256 == revision.reconstruction_plan_sha256,
            )
        )
        if report is None or plan is None:
            raise ModernizationBaselineNotEligibleError(
                "The generated revision's report or reconstruction plan lineage is incomplete."
            )

        if (
            revision.source_manifest_sha256 != job.manifest_sha256
            or report.source_manifest_sha256 != job.manifest_sha256
            or plan.source_manifest_sha256 != job.manifest_sha256
            or plan.analysis_report_id != report.id
            or plan.analysis_report_revision != report.revision
            or plan.analysis_report_sha256 != report.content_sha256
            or revision.parent_project_id != parent_project_id
            or revision.outcome
            not in {ReconstructionOutcome.SUCCESS, ReconstructionOutcome.PARTIAL}
        ):
            raise ModernizationBaselineNotEligibleError(
                "The selected revision does not match the immutable source evidence lineage."
            )

        storage_intents = (
            await session.scalars(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.id.in_(
                        {revision.archive_write_intent_id, revision.manifest_write_intent_id}
                    )
                )
            )
        ).all()
        if len(storage_intents) != 2 or any(
            intent.project_id != parent_project_id
            or intent.reconstruction_job_id != reconstruction_job_id
            or intent.object_kind != StorageWriteIntentObjectKind.PERSISTENT_STORAGE
            or intent.state != StorageWriteIntentState.PUBLISHED
            for intent in storage_intents
        ):
            raise ModernizationBaselineNotEligibleError(
                "The baseline archive and manifest are not both published under "
                "this project and job."
            )

        if (
            canonical_artifact_sha256(
                report.payload,
                payload_schema_version=report.payload_schema_version,
                canonicalization_version=report.canonicalization_version,
            )
            != report.content_sha256
            or canonical_artifact_sha256(
                plan.payload,
                payload_schema_version=plan.payload_schema_version,
                canonicalization_version=plan.canonicalization_version,
            )
            != plan.content_sha256
        ):
            raise ModernizationBaselineNotEligibleError(
                "The source report or reconstruction plan failed its canonical hash check."
            )

        if revision.outcome == ReconstructionOutcome.PARTIAL:
            expected_codes = revision.limitation_codes
            if (
                not acknowledge_partial_baseline
                or not expected_codes
                or sorted(supplied_codes) != sorted(expected_codes)
            ):
                raise ModernizationAcknowledgementError(
                    "All exact baseline limitation codes require explicit acknowledgment."
                )
        elif acknowledge_partial_baseline or supplied_codes:
            raise ModernizationAcknowledgementError(
                "A successful baseline cannot include partial-baseline acknowledgments."
            )

        validation_results = (
            await session.scalars(
                select(GeneratedProjectValidationResult)
                .where(
                    GeneratedProjectValidationResult.generated_project_revision_id == revision.id,
                    GeneratedProjectValidationResult.archive_sha256 == revision.archive_sha256,
                    GeneratedProjectValidationResult.source_manifest_sha256
                    == revision.source_manifest_sha256,
                )
                .order_by(
                    GeneratedProjectValidationResult.profile,
                    GeneratedProjectValidationResult.validation_attempt_number.desc(),
                )
            )
        ).all()
        latest_by_profile: dict[str, GeneratedProjectValidationResult] = {}
        for result in validation_results:
            latest_by_profile.setdefault(result.profile, result)
        if not REQUIRED_BASELINE_PROFILES.issubset(latest_by_profile):
            raise ModernizationBaselineNotEligibleError(
                "The baseline is missing mandatory M12.6 validation evidence."
            )
        if any(
            latest_by_profile[profile].status != "succeeded"
            or not latest_by_profile[profile].cleanup_succeeded
            for profile in REQUIRED_BASELINE_PROFILES
        ):
            raise ModernizationBaselineNotEligibleError(
                "The baseline does not have successful mandatory validation and cleanup evidence."
            )

        run = ModernizationRun(
            id=uuid4(),
            parent_project_id=parent_project_id,
            reconstruction_project_id=session_record.id,
            reconstruction_job_id=job.id,
            created_by_user_id=created_by_user_id,
            input_revision_id=revision.id,
            input_archive_sha256=revision.archive_sha256,
            input_file_manifest_sha256=revision.file_manifest_sha256,
            source_manifest_sha256=job.manifest_sha256,
            analysis_report_id=report.id,
            analysis_report_revision=report.revision,
            analysis_report_sha256=report.content_sha256,
            reconstruction_plan_id=plan.id,
            reconstruction_plan_revision=plan.revision,
            reconstruction_plan_sha256=plan.content_sha256,
            input_outcome=revision.outcome.value,
            partial_baseline_acknowledged=revision.outcome == ReconstructionOutcome.PARTIAL,
            acknowledged_limitation_codes=(
                list(revision.limitation_codes)
                if revision.outcome == ReconstructionOutcome.PARTIAL
                else []
            ),
            status=ModernizationRunStatus.QUEUED,
            attempt_count=0,
        )
        operation = ProcessingOperation(
            id=uuid4(),
            project_id=parent_project_id,
            reconstruction_job_id=job.id,
            modernization_run_id=run.id,
            operation_type=ProcessingOperationType.MODERNIZATION_ANALYSIS,
            operation_key=f"modernization-analysis:{run.id}",
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(run)
        await session.flush()
        session.add(operation)
        await session.flush()
        return run


async def cancel_modernization_run(
    session: AsyncSession,
    *,
    parent_project_id: UUID,
    run_id: UUID,
) -> ModernizationRun:
    """Cancel an active child run and invalidate every currently held worker lease.

    Acquire row locks in project, run, operation order, shared with modernization completion
    and failure transitions.
    """

    if session.in_transaction():
        raise ModernizationAdmissionError(
            "Modernization cancellation requires ownership of the session transaction."
        )

    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == parent_project_id).with_for_update()
        )
        if project is None or project.status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
            raise ModernizationProjectNotFoundError("The parent project is not available.")
        run = await session.scalar(
            select(ModernizationRun)
            .where(
                ModernizationRun.id == run_id,
                ModernizationRun.parent_project_id == parent_project_id,
            )
            .with_for_update()
        )
        if run is None:
            raise ModernizationBaselineNotFoundError("The modernization run was not found.")
        if run.status == ModernizationRunStatus.CANCELED:
            return run
        if run.status not in {ModernizationRunStatus.QUEUED, ModernizationRunStatus.RUNNING}:
            raise ModernizationRunNotCancelableError(
                "A terminal modernization run cannot be canceled."
            )

        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.modernization_run_id == run.id,
                ProcessingOperation.project_id == parent_project_id,
                ProcessingOperation.reconstruction_job_id == run.reconstruction_job_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.MODERNIZATION_ANALYSIS,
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
        if operation is None:
            raise ModernizationRunNotCancelableError(
                "The modernization run has no active processing operation."
            )

        operation.status = ProcessingOperationStatus.CANCELLED
        operation.lease_generation += 1
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = "USER_CANCELED"
        operation.last_error = "The project writer canceled modernization processing."
        operation.last_attempt_finished_at = func.clock_timestamp()
        run.status = ModernizationRunStatus.CANCELED
        run.outcome = ModernizationOutcome.CANCELED
        run.last_error_code = operation.last_error_code
        run.last_error = operation.last_error
        await session.flush()
        return run
