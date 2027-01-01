from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    SecurityAuditAction,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import ModernizationRun
from backend.app.services.security_audit import record_user_action

PROJECT_PURGE_OPERATION_KEY = "parent-project-purge-v1"


class ProjectDeletionError(RuntimeError):
    """Base error for parent-project deletion admission."""


class ProjectDeletionNotFoundError(ProjectDeletionError):
    """The requested parent project does not exist."""


class ProjectDeletionIntegrityError(ProjectDeletionError):
    """The project tombstone has no matching durable purge operation."""


async def request_project_deletion(
    session: AsyncSession, project_id: UUID, *, actor_user_id: UUID
) -> ProcessingOperation:
    """Tombstone a project and enqueue its idempotent purge operation atomically."""

    if session.in_transaction():
        raise ProjectDeletionError("Project deletion requires ownership of the transaction.")

    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None:
            raise ProjectDeletionNotFoundError("The requested project does not exist.")

        existing_operation = await session.scalar(
            select(ProcessingOperation).where(
                ProcessingOperation.project_id == project_id,
                ProcessingOperation.operation_type == ProcessingOperationType.PROJECT_PURGE,
                ProcessingOperation.operation_key == PROJECT_PURGE_OPERATION_KEY,
            )
        )
        if project.status in {ProjectStatus.DELETING, ProjectStatus.DELETED}:
            if existing_operation is None:
                raise ProjectDeletionIntegrityError(
                    "The project tombstone has no durable purge operation."
                )
            return existing_operation
        if project.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}:
            raise ProjectDeletionIntegrityError("The project is in an unsupported deletion state.")
        if existing_operation is not None:
            raise ProjectDeletionIntegrityError(
                "An untombstoned project already has a purge operation."
            )

        run_ids = select(ModernizationRun.id).where(
            ModernizationRun.parent_project_id == project_id
        )
        await session.execute(
            update(ProcessingOperation)
            .where(
                ProcessingOperation.modernization_run_id.in_(run_ids),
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
                ModernizationRun.parent_project_id == project_id,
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

        operation = ProcessingOperation(
            id=uuid4(),
            project_id=project_id,
            file_asset_id=None,
            operation_type=ProcessingOperationType.PROJECT_PURGE,
            operation_key=PROJECT_PURGE_OPERATION_KEY,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        project.status = ProjectStatus.DELETING
        project.deletion_started_at = func.clock_timestamp()
        record_user_action(
            session,
            SecurityAuditAction.PROJECT_DELETION_REQUESTED,
            actor_user_id=actor_user_id,
            workspace_id=project.workspace_id,
            project_id=project_id,
        )
        await session.flush()
        return operation
