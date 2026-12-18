from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project

PROJECT_PURGE_OPERATION_KEY = "parent-project-purge-v1"


class ProjectDeletionError(RuntimeError):
    """Base error for parent-project deletion admission."""


class ProjectDeletionNotFoundError(ProjectDeletionError):
    """The requested parent project does not exist."""


class ProjectDeletionIntegrityError(ProjectDeletionError):
    """The project tombstone has no matching durable purge operation."""


async def request_project_deletion(session: AsyncSession, project_id: UUID) -> ProcessingOperation:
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
        await session.flush()
        return operation
