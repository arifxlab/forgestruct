"""Batches of files that are uploaded together but succeed or fail one by one."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileRegistrationStatus,
    IngestionSourceType,
    IngestionStatus,
    ProjectStatus,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.services.file_registration import InvalidFileMetadataError
from backend.app.services.registration_recovery import (
    DISCARDABLE_STATUSES,
    discard_locked_registration,
)

MAX_RELATIVE_PATH_LENGTH = 1024
MAX_RELATIVE_PATH_DEPTH = 32
_OPEN_STATUSES = (IngestionStatus.PENDING, IngestionStatus.PROCESSING)
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")


class BatchNotFoundError(LookupError):
    """Raised when the batch does not exist in the given project."""


class BatchNotEligibleError(ValueError):
    """Raised when the batch's state does not allow the action."""


class InvalidRelativePathError(InvalidFileMetadataError):
    """Raised when a path could point outside the uploaded directory or is not portable."""


@dataclass(frozen=True, slots=True)
class BatchSummary:
    batch: IngestionBatch
    file_count: int = 0
    total_bytes: int = 0
    by_status: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BatchPage:
    items: Sequence[BatchSummary]
    total: int


def validate_relative_path(relative_path: str, *, filename: str) -> str:
    """Accept a path exactly as given, or reject it. It is a label and never a storage location."""

    if not relative_path or len(relative_path) > MAX_RELATIVE_PATH_LENGTH:
        raise InvalidRelativePathError("The relative path is empty or too long.")
    if "\\" in relative_path or _CONTROL_CHARACTER.search(relative_path):
        raise InvalidRelativePathError("The relative path contains a forbidden character.")
    try:
        relative_path.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InvalidRelativePathError("The relative path is not valid Unicode.") from error
    parts = relative_path.split("/")
    if len(parts) > MAX_RELATIVE_PATH_DEPTH:
        raise InvalidRelativePathError("The relative path has too many levels.")
    if any(part.strip() in {"", ".", ".."} or len(part) > 255 for part in parts):
        raise InvalidRelativePathError("The relative path has an invalid component.")
    if re.fullmatch(r"[A-Za-z]:", parts[0]):
        raise InvalidRelativePathError("The relative path must not be absolute.")
    if parts[-1].strip() != filename:
        raise InvalidRelativePathError("The relative path does not end with the file's name.")
    return relative_path


async def create_batch(
    session: AsyncSession,
    *,
    project_id: UUID,
    source_type: IngestionSourceType,
    name: str | None,
    expected_file_count: int | None,
) -> BatchSummary:
    async with session.begin():
        project_status = await session.scalar(
            select(Project.status).where(Project.id == project_id).with_for_update(read=True)
        )
        if project_status is None:
            raise BatchNotFoundError("The project does not exist.")
        if project_status != ProjectStatus.ACTIVE:
            raise BatchNotEligibleError("Files can only be added to an active project.")
        batch = IngestionBatch(
            project_id=project_id,
            source_type=source_type,
            name=name,
            expected_file_count=expected_file_count,
        )
        session.add(batch)
        await session.flush()
    return BatchSummary(batch)


async def _summarize(
    session: AsyncSession, batches: Sequence[IngestionBatch]
) -> list[BatchSummary]:
    """Derive every total from the registrations, so that no counter can drift."""

    rows = await session.execute(
        select(
            FileRegistrationOperation.ingestion_batch_id,
            FileRegistrationOperation.status,
            func.count(),
            func.coalesce(func.sum(FileRegistrationOperation.size_bytes), 0),
        )
        .where(FileRegistrationOperation.ingestion_batch_id.in_([batch.id for batch in batches]))
        .group_by(FileRegistrationOperation.ingestion_batch_id, FileRegistrationOperation.status)
    )
    counts: dict[UUID | None, dict[str, int]] = {}
    sizes: dict[UUID | None, int] = {}
    for batch_id, status, count, size in rows:
        counts.setdefault(batch_id, {})[status.value] = int(count)
        if status != FileRegistrationStatus.DISCARDED:
            sizes[batch_id] = sizes.get(batch_id, 0) + int(size)
    return [
        BatchSummary(
            batch=batch,
            file_count=sum(counts.get(batch.id, {}).values()),
            total_bytes=sizes.get(batch.id, 0),
            by_status=counts.get(batch.id, {}),
        )
        for batch in batches
    ]


async def list_batches(
    session: AsyncSession, *, project_id: UUID, limit: int, offset: int
) -> BatchPage:
    total = await session.scalar(
        select(func.count())
        .select_from(IngestionBatch)
        .where(IngestionBatch.project_id == project_id)
    )
    batches = (
        await session.scalars(
            select(IngestionBatch)
            .where(IngestionBatch.project_id == project_id)
            .order_by(IngestionBatch.created_at.desc(), IngestionBatch.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return BatchPage(items=await _summarize(session, batches), total=int(total or 0))


async def get_batch(session: AsyncSession, *, project_id: UUID, batch_id: UUID) -> BatchSummary:
    batch = await session.scalar(
        select(IngestionBatch).where(
            IngestionBatch.id == batch_id, IngestionBatch.project_id == project_id
        )
    )
    if batch is None:
        raise BatchNotFoundError("The batch does not exist in this project.")
    return (await _summarize(session, [batch]))[0]


async def _lock_open_batch(
    session: AsyncSession, *, project_id: UUID, batch_id: UUID
) -> IngestionBatch:
    """Lock the project, then the batch. Completing files may still refer to both."""

    await session.execute(
        select(Project.id).where(Project.id == project_id).with_for_update(read=True)
    )
    batch: IngestionBatch | None = await session.scalar(
        select(IngestionBatch)
        .where(IngestionBatch.id == batch_id, IngestionBatch.project_id == project_id)
        .with_for_update(key_share=True)
    )
    if batch is None:
        raise BatchNotFoundError("The batch does not exist in this project.")
    if batch.status not in _OPEN_STATUSES:
        raise BatchNotEligibleError("The batch is already closed.")
    return batch


async def complete_batch(
    session: AsyncSession, *, project_id: UUID, batch_id: UUID
) -> BatchSummary:
    """Close the batch to new files. Accepted files continue to their own outcomes."""

    async with session.begin():
        batch = await _lock_open_batch(session, project_id=project_id, batch_id=batch_id)
        if batch.status == IngestionStatus.PENDING:
            raise BatchNotEligibleError("The batch has no files. Cancel it instead.")
        batch.status = IngestionStatus.COMPLETED
        batch.completed_at = await session.scalar(select(func.clock_timestamp()))
        await session.flush()
        await session.refresh(batch)
        return (await _summarize(session, [batch]))[0]


async def cancel_batch(
    session: AsyncSession, *, project_id: UUID, batch_id: UUID, actor_user_id: UUID
) -> tuple[BatchSummary, list[UUID]]:
    """Close the batch and discard its unfinished files; return the discarded registrations.

    Registered files stay. A file that a worker is processing right now still finishes, and
    quarantined content stays until a manager decides about it.
    """

    async with session.begin():
        batch = await _lock_open_batch(session, project_id=project_id, batch_id=batch_id)
        operations = (
            await session.scalars(
                select(FileRegistrationOperation)
                .where(
                    FileRegistrationOperation.ingestion_batch_id == batch_id,
                    FileRegistrationOperation.status.in_(
                        DISCARDABLE_STATUSES - {FileRegistrationStatus.QUARANTINED}
                    ),
                )
                .order_by(FileRegistrationOperation.id)
                .with_for_update()
            )
        ).all()
        for operation in operations:
            await discard_locked_registration(
                session,
                operation,
                actor_user_id=actor_user_id,
                may_manage_quarantine=False,
                reason="The batch was cancelled.",
            )
        batch.status = IngestionStatus.CANCELLED
        batch.completed_at = await session.scalar(select(func.clock_timestamp()))
        await session.flush()
        await session.refresh(batch)
        summary = (await _summarize(session, [batch]))[0]
    return summary, [operation.id for operation in operations]
