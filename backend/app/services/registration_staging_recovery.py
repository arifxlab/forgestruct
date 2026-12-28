"""Finish staging cleanup that a completed registration still owes.

A worker deletes the staged copy right after it commits a registration. It can lose the commit
acknowledgement, crash, or fail to delete, and nothing would then retry. PostgreSQL still records
the debt: a completed operation whose ready-staging intent is not purged.

Releases before durable intents could also leave a second hard link in the incoming directory.
Closing a ready intent records that link first, so its bytes stay in the staging quota. Ready
intents that an earlier release closed without this check are picked up here as well.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileRegistrationStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.staging_quota import is_unchecked_legacy_staging
from backend.app.services.storage_write_intents import (
    begin_registration_staging_cleanup,
    finish_registration_staging_cleanup,
)
from backend.app.staging.protocols import DurableStagingBackend

logger = get_logger(__name__)

RECOVERY_BATCH_SIZE = 50


@dataclass(frozen=True, slots=True)
class StagingRecoveryResult:
    """Operation IDs handled by one recovery batch, by outcome."""

    recovered: tuple[UUID, ...] = ()
    skipped: tuple[UUID, ...] = ()
    failed: tuple[UUID, ...] = ()

    @property
    def claimed_count(self) -> int:
        return len(self.recovered) + len(self.skipped) + len(self.failed)


@dataclass(frozen=True, slots=True)
class StagingCleanupBacklog:
    """Completed registrations whose staged copy is not yet confirmed deleted."""

    pending_count: int
    oldest_age_seconds: float | None


def _owes_staging_cleanup() -> ColumnElement[bool]:
    """Match committed registrations, and closed legacy intents of any registration.

    Deleted files belong to the purge worker.
    """

    owes_deletion = and_(
        StorageWriteIntent.registration_operation_id == FileRegistrationOperation.id,
        StorageWriteIntent.backend == "local",
        StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
        StorageWriteIntent.object_key == FileRegistrationOperation.staging_key,
        StorageWriteIntent.state.in_(
            (StorageWriteIntentState.PUBLISHED, StorageWriteIntentState.PURGE_PENDING)
        ),
        FileRegistrationOperation.status == FileRegistrationStatus.COMPLETED,
    )
    return or_(owes_deletion, is_unchecked_legacy_staging())


async def delete_completed_registration_staging(
    session_factory: async_sessionmaker[AsyncSession],
    staging: DurableStagingBackend,
    operation_id: UUID,
    staging_key: str,
) -> bool:
    """Delete a completed registration's staged copy; return False if nothing was owed.

    The registration is checked again under the object's staging gate, so an operation that is
    not committed as completed keeps its content. A leftover incoming link is recorded, not deleted.
    """

    async def before_delete() -> bool:
        incoming_size = await staging.incoming_size(staging_key)
        async with session_factory() as session:
            return await begin_registration_staging_cleanup(
                session, operation_id, staging_key, incoming_size=incoming_size
            )

    async def after_delete() -> None:
        async with session_factory() as session:
            await finish_registration_staging_cleanup(session, operation_id, staging_key)

    return await staging.delete_ready_with_intent(staging_key, before_delete, after_delete)


async def measure_staging_cleanup_backlog(session: AsyncSession) -> StagingCleanupBacklog:
    """Count owed cleanups and age the oldest from the end of its registration."""

    pending_count, oldest_age_seconds = (
        await session.execute(
            select(
                func.count(),
                func.extract(
                    "epoch",
                    func.clock_timestamp()
                    - func.min(FileRegistrationOperation.last_attempt_finished_at),
                ),
            )
            .select_from(StorageWriteIntent)
            .join(FileRegistrationOperation, _owes_staging_cleanup())
        )
    ).one()
    return StagingCleanupBacklog(
        pending_count=int(pending_count),
        oldest_age_seconds=(
            round(float(oldest_age_seconds), 3) if oldest_age_seconds is not None else None
        ),
    )


class RegistrationStagingRecovery:
    """Retry owed staging cleanups in batches that several workers can share."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        staging: DurableStagingBackend,
        *,
        retry_seconds: int,
        batch_size: int = RECOVERY_BATCH_SIZE,
    ) -> None:
        self._session_factory = session_factory
        self._staging = staging
        self._retry_delay = timedelta(seconds=retry_seconds)
        self._batch_size = batch_size

    async def run_once(self) -> StagingRecoveryResult:
        """Claim one batch of due cleanups and attempt each of them once."""

        recovered: list[UUID] = []
        skipped: list[UUID] = []
        failed: list[UUID] = []
        for operation_id, staging_key in await self._claim_due():
            try:
                deleted = await delete_completed_registration_staging(
                    self._session_factory, self._staging, operation_id, staging_key
                )
            except Exception as error:
                failed.append(operation_id)
                logger.warning(
                    "Interrupted registration staging cleanup failed again",
                    extra={
                        "event": "registration_staging_cleanup_recovery_failed",
                        "operation_id": str(operation_id),
                        **describe_exception(error),
                    },
                )
                continue
            if not deleted:
                skipped.append(operation_id)
                continue
            recovered.append(operation_id)
            logger.info(
                "Interrupted registration staging cleanup finished",
                extra={
                    "event": "registration_staging_cleanup_recovered",
                    "operation_id": str(operation_id),
                },
            )
        return StagingRecoveryResult(tuple(recovered), tuple(skipped), tuple(failed))

    async def _claim_due(self) -> Sequence[tuple[UUID, str]]:
        """Commit a new updated_at on each claimed intent before touching its file.

        The timestamp is the durable retry schedule: another worker cannot claim the same rows,
        a crash only delays them, and objects that keep failing move behind the others.
        """

        async with self._session_factory() as session, session.begin():
            rows = (
                await session.execute(
                    select(
                        StorageWriteIntent.id,
                        FileRegistrationOperation.id,
                        StorageWriteIntent.object_key,
                    )
                    .join(FileRegistrationOperation, _owes_staging_cleanup())
                    .where(
                        StorageWriteIntent.updated_at <= func.clock_timestamp() - self._retry_delay
                    )
                    .order_by(StorageWriteIntent.updated_at, StorageWriteIntent.id)
                    .limit(self._batch_size)
                    .with_for_update(of=StorageWriteIntent, skip_locked=True)
                )
            ).all()
            if rows:
                await session.execute(
                    update(StorageWriteIntent)
                    .where(StorageWriteIntent.id.in_([intent_id for intent_id, _, _ in rows]))
                    .values(updated_at=func.clock_timestamp())
                )
        return [(operation_id, staging_key) for _, operation_id, staging_key in rows]
