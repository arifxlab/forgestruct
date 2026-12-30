"""Database-backed claiming of durable processing operations."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileAssetStatus,
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionJobStatus,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import ModernizationRun, ReconstructionJob
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_events import (
    OperationStateBefore,
    record_processing_operation_event,
)

logger = get_logger(__name__)


class ProcessingClaimConfigurationError(ValueError):
    """Raised when processing claim configuration is invalid."""


class ProcessingClaimTransactionError(RuntimeError):
    """Raised when the claim service does not own the transaction."""


def _validate_claim_input(
    *,
    worker_id: str,
    lease_seconds: int,
    max_attempts: int,
) -> str:
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ProcessingClaimConfigurationError("Worker ID must be a non-empty string.")

    normalized_worker_id = worker_id.strip()

    if len(normalized_worker_id) > 150:
        raise ProcessingClaimConfigurationError("Worker ID must not exceed 150 characters.")

    if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool):
        raise ProcessingClaimConfigurationError("Lease duration must be an integer.")

    if lease_seconds <= 0:
        raise ProcessingClaimConfigurationError("Lease duration must be greater than zero.")

    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool):
        raise ProcessingClaimConfigurationError("Maximum attempts must be an integer.")

    if max_attempts <= 0:
        raise ProcessingClaimConfigurationError("Maximum attempts must be greater than zero.")

    return normalized_worker_id


def _record_automatic_recovery(
    session: AsyncSession,
    operation: ProcessingOperation,
    *,
    before: OperationStateBefore,
    occurred_at: datetime,
) -> None:
    exhausted = operation.status == ProcessingOperationStatus.NEEDS_ATTENTION
    record_processing_operation_event(
        session,
        operation,
        action=(
            ProcessingOperationEventAction.ATTEMPTS_EXHAUSTED
            if exhausted
            else ProcessingOperationEventAction.LEASE_RECLAIMED
        ),
        before=before,
        actor_user_id=None,
        reason=(
            "No attempts were left when a worker tried to claim the operation."
            if exhausted
            else "The lease expired before its worker finished."
        ),
        occurred_at=occurred_at,
    )


async def claim_next_processing_operation(
    session: AsyncSession,
    *,
    worker_id: str,
    lease_seconds: int,
    settings: Settings | None = None,
) -> ProcessingClaim | None:
    """Atomically claim one eligible processing operation."""

    if session.in_transaction():
        raise ProcessingClaimTransactionError(
            "Processing claim service requires ownership of the session transaction."
        )

    effective_settings = settings or get_settings()
    normalized_worker_id = _validate_claim_input(
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        max_attempts=effective_settings.processing_worker_max_attempts,
    )

    async with session.begin():
        current_time = func.clock_timestamp()
        eligibility = or_(
            ProcessingOperation.status == ProcessingOperationStatus.PENDING,
            (
                (ProcessingOperation.status == ProcessingOperationStatus.RETRY_WAIT)
                & (ProcessingOperation.next_attempt_at <= current_time)
            ),
            (
                (ProcessingOperation.status == ProcessingOperationStatus.PROCESSING)
                & (ProcessingOperation.lease_expires_at <= current_time)
            ),
        )
        asset_status_eligibility = or_(
            and_(
                ProcessingOperation.operation_type == ProcessingOperationType.FILE_PURGE,
                FileAsset.status == FileAssetStatus.DELETED,
            ),
            and_(
                ProcessingOperation.operation_type == ProcessingOperationType.PROJECT_PURGE,
                Project.status == ProjectStatus.DELETING,
            ),
            and_(
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                Project.status.in_({ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}),
                ReconstructionJob.status.in_(
                    {ReconstructionJobStatus.QUEUED, ReconstructionJobStatus.RUNNING}
                ),
            ),
            and_(
                ProcessingOperation.operation_type.in_(
                    {
                        ProcessingOperationType.RECONSTRUCTION_GENERATION,
                        ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                        ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                    }
                ),
                Project.status.in_({ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}),
                ReconstructionJob.status == ReconstructionJobStatus.RUNNING,
            ),
            and_(
                ProcessingOperation.operation_type
                == ProcessingOperationType.MODERNIZATION_ANALYSIS,
                Project.status == ProjectStatus.ACTIVE,
                ReconstructionJob.status == ReconstructionJobStatus.SUCCEEDED,
                ModernizationRun.status.in_(
                    {ModernizationRunStatus.QUEUED, ModernizationRunStatus.RUNNING}
                ),
            ),
            and_(
                ProcessingOperation.operation_type.notin_(
                    {
                        ProcessingOperationType.FILE_PURGE,
                        ProcessingOperationType.PROJECT_PURGE,
                        ProcessingOperationType.RECONSTRUCTION_GENERATION,
                        ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                        ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                        ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                        ProcessingOperationType.MODERNIZATION_ANALYSIS,
                    }
                ),
                FileAsset.status != FileAssetStatus.DELETED,
                Project.status.notin_({ProjectStatus.DELETING, ProjectStatus.DELETED}),
            ),
        )

        excluded_operation_ids: set[UUID] = set()
        modernization_candidates_only = False
        while True:
            candidate_statement = (
                select(ProcessingOperation)
                .outerjoin(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
                .outerjoin(
                    ReconstructionJob,
                    ReconstructionJob.id == ProcessingOperation.reconstruction_job_id,
                )
                .outerjoin(
                    ModernizationRun,
                    ModernizationRun.id == ProcessingOperation.modernization_run_id,
                )
                .join(
                    Project,
                    Project.id
                    == func.coalesce(ProcessingOperation.project_id, FileAsset.project_id),
                )
                .where(eligibility, asset_status_eligibility)
                .order_by(
                    ProcessingOperation.created_at,
                    ProcessingOperation.id,
                )
                .limit(1)
            )
            if excluded_operation_ids:
                candidate_statement = candidate_statement.where(
                    ProcessingOperation.id.not_in(excluded_operation_ids)
                )
            if modernization_candidates_only:
                candidate_statement = candidate_statement.where(
                    ProcessingOperation.operation_type
                    == ProcessingOperationType.MODERNIZATION_ANALYSIS
                )
            candidate = await session.scalar(candidate_statement)
            if candidate is None:
                return None

            if candidate.operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS:
                if (
                    candidate.project_id is None
                    or candidate.reconstruction_job_id is None
                    or candidate.modernization_run_id is None
                ):
                    raise RuntimeError(
                        "A modernization operation has incomplete ownership lineage."
                    )

                # All modernization lifecycle writers use this order. The initial candidate
                # query is deliberately unlocked; ownership and eligibility are revalidated
                # after acquiring each lock so no operation row is held while waiting for Project.
                project = await session.scalar(
                    select(Project)
                    .where(Project.id == candidate.project_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                run = await session.scalar(
                    select(ModernizationRun)
                    .where(
                        ModernizationRun.id == candidate.modernization_run_id,
                        ModernizationRun.parent_project_id == candidate.project_id,
                        ModernizationRun.reconstruction_job_id == candidate.reconstruction_job_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                operation = await session.scalar(
                    select(ProcessingOperation)
                    .where(
                        ProcessingOperation.id == candidate.id,
                        ProcessingOperation.file_asset_id.is_(None),
                        ProcessingOperation.project_id == candidate.project_id,
                        ProcessingOperation.reconstruction_job_id
                        == candidate.reconstruction_job_id,
                        ProcessingOperation.modernization_run_id == candidate.modernization_run_id,
                        ProcessingOperation.operation_type
                        == ProcessingOperationType.MODERNIZATION_ANALYSIS,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                job_status = await session.scalar(
                    select(ReconstructionJob.status).where(
                        ReconstructionJob.id == candidate.reconstruction_job_id
                    )
                )
                database_now: datetime | None = await session.scalar(select(func.clock_timestamp()))
                if database_now is None:
                    raise RuntimeError(
                        "Database clock returned no timestamp while claiming an operation."
                    )

                if (
                    project is None
                    or project.status != ProjectStatus.ACTIVE
                    or run is None
                    or run.status
                    not in {ModernizationRunStatus.QUEUED, ModernizationRunStatus.RUNNING}
                    or operation is None
                    or job_status != ReconstructionJobStatus.SUCCEEDED
                    or run.attempt_count != operation.attempt_count
                    or not (
                        operation.status == ProcessingOperationStatus.PENDING
                        or (
                            operation.status == ProcessingOperationStatus.RETRY_WAIT
                            and operation.next_attempt_at is not None
                            and operation.next_attempt_at <= database_now
                        )
                        or (
                            operation.status == ProcessingOperationStatus.PROCESSING
                            and operation.lease_expires_at is not None
                            and operation.lease_expires_at <= database_now
                        )
                    )
                ):
                    excluded_operation_ids.add(candidate.id)
                    continue

                before = OperationStateBefore.of(operation)
                recovered_expired_lease = operation.status == ProcessingOperationStatus.PROCESSING
                if recovered_expired_lease:
                    operation.recovery_count += 1
                    operation.last_recovered_at = database_now
                    operation.last_attempt_finished_at = database_now

                if operation.attempt_count >= effective_settings.processing_worker_max_attempts:
                    operation.status = ProcessingOperationStatus.NEEDS_ATTENTION
                    if recovered_expired_lease:
                        operation.lease_generation += 1
                    operation.lease_owner = None
                    operation.lease_expires_at = None
                    operation.next_attempt_at = None
                    operation.last_error_code = (
                        operation.last_error_code or "PROCESSING_ATTEMPTS_EXHAUSTED"
                    )
                    operation.last_error = operation.last_error or (
                        "The processing operation exhausted its configured attempt limit."
                    )
                    if run.status == ModernizationRunStatus.RUNNING:
                        run.status = ModernizationRunStatus.FAILED
                        run.outcome = ModernizationOutcome.FAILURE
                        run.last_error_code = operation.last_error_code
                        run.last_error = operation.last_error
                    logger.warning(
                        "Processing operation exhausted its attempts",
                        extra={
                            "event": "processing_attempts_exhausted",
                            "operation_id": operation.id,
                            "worker_id": worker_id,
                            "outcome": ProcessingOperationStatus.NEEDS_ATTENTION.value,
                            "error_code": "PROCESSING_ATTEMPTS_EXHAUSTED",
                        },
                    )
                    _record_automatic_recovery(
                        session, operation, before=before, occurred_at=database_now
                    )
                    await session.flush()
                    continue

                lease_expires_at = database_now + timedelta(seconds=lease_seconds)
                operation.status = ProcessingOperationStatus.PROCESSING
                operation.attempt_count += 1
                operation.lease_generation += 1
                operation.lease_owner = normalized_worker_id
                operation.lease_expires_at = lease_expires_at
                operation.next_attempt_at = None
                operation.last_attempt_started_at = database_now
                operation.last_attempt_finished_at = None
                run.status = ModernizationRunStatus.RUNNING
                run.attempt_count = operation.attempt_count
                run.last_error_code = None
                run.last_error = None
                if recovered_expired_lease:
                    _record_automatic_recovery(
                        session, operation, before=before, occurred_at=database_now
                    )
                await session.flush()

                if recovered_expired_lease:
                    logger.warning(
                        "Processing operation reclaimed after its lease expired",
                        extra={
                            "event": "processing_operation_lease_recovered",
                            "operation_id": operation.id,
                            "worker_id": normalized_worker_id,
                            "lease_generation": operation.lease_generation,
                            "recovery_count": operation.recovery_count,
                            "outcome": "reclaimed",
                        },
                    )

                return ProcessingClaim(
                    operation_id=operation.id,
                    file_asset_id=operation.file_asset_id,
                    operation_type=operation.operation_type.value,
                    attempt_count=operation.attempt_count,
                    lease_generation=operation.lease_generation,
                    lease_owner=normalized_worker_id,
                    lease_expires_at=lease_expires_at,
                    project_id=operation.project_id,
                    reconstruction_job_id=operation.reconstruction_job_id,
                    modernization_run_id=operation.modernization_run_id,
                )

            statement = (
                select(ProcessingOperation)
                .outerjoin(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
                .outerjoin(
                    ReconstructionJob,
                    ReconstructionJob.id == ProcessingOperation.reconstruction_job_id,
                )
                .outerjoin(
                    ModernizationRun,
                    ModernizationRun.id == ProcessingOperation.modernization_run_id,
                )
                .join(
                    Project,
                    Project.id
                    == func.coalesce(ProcessingOperation.project_id, FileAsset.project_id),
                )
                .where(
                    eligibility,
                    asset_status_eligibility,
                    ProcessingOperation.operation_type
                    != ProcessingOperationType.MODERNIZATION_ANALYSIS,
                )
                .order_by(
                    ProcessingOperation.created_at,
                    ProcessingOperation.id,
                )
                .limit(1)
                .with_for_update(of=ProcessingOperation, skip_locked=True)
            )
            if excluded_operation_ids:
                statement = statement.where(ProcessingOperation.id.not_in(excluded_operation_ids))
            operation = await session.scalar(statement)
            if operation is None:
                modernization_candidates_only = True
                continue

            database_now = await session.scalar(select(func.clock_timestamp()))
            if database_now is None:
                raise RuntimeError(
                    "Database clock returned no timestamp while claiming an operation."
                )

            before = OperationStateBefore.of(operation)
            recovered_expired_lease = operation.status == ProcessingOperationStatus.PROCESSING
            if recovered_expired_lease:
                operation.recovery_count += 1
                operation.last_recovered_at = database_now
                operation.last_attempt_finished_at = database_now

            if operation.attempt_count >= effective_settings.processing_worker_max_attempts:
                operation.status = ProcessingOperationStatus.NEEDS_ATTENTION
                if recovered_expired_lease:
                    operation.lease_generation += 1
                operation.lease_owner = None
                operation.lease_expires_at = None
                operation.next_attempt_at = None
                operation.last_error_code = (
                    operation.last_error_code or "PROCESSING_ATTEMPTS_EXHAUSTED"
                )
                operation.last_error = operation.last_error or (
                    "The processing operation exhausted its configured attempt limit."
                )
                logger.warning(
                    "Processing operation exhausted its attempts",
                    extra={
                        "event": "processing_attempts_exhausted",
                        "operation_id": operation.id,
                        "worker_id": worker_id,
                        "outcome": ProcessingOperationStatus.NEEDS_ATTENTION.value,
                        "error_code": "PROCESSING_ATTEMPTS_EXHAUSTED",
                    },
                )
                _record_automatic_recovery(
                    session, operation, before=before, occurred_at=database_now
                )
                await session.flush()
                continue

            lease_expires_at = database_now + timedelta(seconds=lease_seconds)
            operation.status = ProcessingOperationStatus.PROCESSING
            operation.attempt_count += 1
            operation.lease_generation += 1
            operation.lease_owner = normalized_worker_id
            operation.lease_expires_at = lease_expires_at
            operation.next_attempt_at = None
            operation.last_attempt_started_at = database_now
            operation.last_attempt_finished_at = None
            if recovered_expired_lease:
                _record_automatic_recovery(
                    session, operation, before=before, occurred_at=database_now
                )
            await session.flush()

            if recovered_expired_lease:
                logger.warning(
                    "Processing operation reclaimed after its lease expired",
                    extra={
                        "event": "processing_operation_lease_recovered",
                        "operation_id": operation.id,
                        "worker_id": normalized_worker_id,
                        "lease_generation": operation.lease_generation,
                        "recovery_count": operation.recovery_count,
                        "outcome": "reclaimed",
                    },
                )

            return ProcessingClaim(
                operation_id=operation.id,
                file_asset_id=operation.file_asset_id,
                operation_type=operation.operation_type.value,
                attempt_count=operation.attempt_count,
                lease_generation=operation.lease_generation,
                lease_owner=normalized_worker_id,
                lease_expires_at=lease_expires_at,
                project_id=operation.project_id,
                reconstruction_job_id=operation.reconstruction_job_id,
                modernization_run_id=operation.modernization_run_id,
            )
