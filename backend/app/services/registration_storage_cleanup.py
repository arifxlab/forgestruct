"""Delete content that no registration will ever use again.

This covers discarded registrations, expired quarantine and interrupted uploads. Each deletion is
decided again under the object's filesystem gate, recorded before the file is touched, and
finished afterwards, so a crash or a failing disk only leaves a recorded debt that is retried.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Self
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileRegistrationStatus,
    RegistrationEventAction,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.registration_recovery import (
    RegistrationNotEligibleError,
    RegistrationNotFoundError,
    discard_registration,
)
from backend.app.services.staging_quota import lock_staging_accounting
from backend.app.services.storage_write_intents import account_for_incoming_staging
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.storage.protocols import StorageBackend

logger = get_logger(__name__)

CLEANUP_BATCH_SIZE = 50
_STAGING_KINDS = (
    StorageWriteIntentObjectKind.STAGING_INCOMING,
    StorageWriteIntentObjectKind.STAGING_READY,
)
# The incoming path goes first: closing the ready intent would otherwise reopen it.
_DELETION_ORDER = {
    StorageWriteIntentObjectKind.STAGING_INCOMING: 0,
    StorageWriteIntentObjectKind.STAGING_READY: 1,
    StorageWriteIntentObjectKind.PERSISTENT_STORAGE: 2,
}


@dataclass(frozen=True, slots=True)
class _OwedDeletion:
    object_kind: StorageWriteIntentObjectKind
    object_key: str
    operation_id: UUID | None


@dataclass(frozen=True, slots=True)
class RegistrationStorageCleanupResult:
    expired_quarantines: int
    deleted: int
    skipped: int
    failed: int

    @property
    def claimed_count(self) -> int:
        return self.deleted + self.skipped + self.failed


def owes_discard_deletion() -> ColumnElement[bool]:
    """Match the open objects of discarded registrations, joined on their operation."""

    return and_(
        StorageWriteIntent.registration_operation_id == FileRegistrationOperation.id,
        StorageWriteIntent.object_kind.in_(tuple(_DELETION_ORDER)),
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
        FileRegistrationOperation.status == FileRegistrationStatus.DISCARDED,
    )


def is_interrupted_upload() -> ColumnElement[bool]:
    """Match staging that this application reserved for an upload nobody registered.

    The storage inventory records files of unknown origin as a single intent that never started a
    write. Those are not matched: they wait for the inventory's own, much longer, minimum age.
    """

    return and_(
        StorageWriteIntent.backend == "local",
        StorageWriteIntent.object_kind.in_(_STAGING_KINDS),
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
        StorageWriteIntent.write_started_at.is_not(None),
        StorageWriteIntent.is_orphan_cleanup.is_(True),
        StorageWriteIntent.registration_operation_id.is_(None),
        StorageWriteIntent.file_asset_id.is_(None),
    )


class RegistrationStorageCleanup:
    """Expire quarantines, then attempt each due deletion once per run."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        staging: DurableStagingBackend,
        storage: StorageBackend,
        *,
        retry_seconds: int,
        abandoned_upload_seconds: int,
        quarantine_retention_days: int,
        batch_size: int = CLEANUP_BATCH_SIZE,
    ) -> None:
        self._session_factory = session_factory
        self._staging = staging
        self._storage = storage
        self._retry_delay = timedelta(seconds=retry_seconds)
        self._abandoned_after = timedelta(seconds=abandoned_upload_seconds)
        self._quarantine_retention = timedelta(days=quarantine_retention_days)
        self._batch_size = batch_size

    @classmethod
    def from_settings(
        cls,
        session_factory: async_sessionmaker[AsyncSession],
        staging: DurableStagingBackend,
        storage: StorageBackend,
        settings: Settings,
    ) -> Self:
        return cls(
            session_factory,
            staging,
            storage,
            retry_seconds=settings.registration_staging_cleanup_retry_seconds,
            abandoned_upload_seconds=settings.registration_abandoned_upload_seconds,
            quarantine_retention_days=settings.quarantine_retention_days,
        )

    async def run_once(self) -> RegistrationStorageCleanupResult:
        expired = await self._expire_quarantines()
        return await self._delete_all(await self._claim_due(), expired)

    async def delete_discarded(self, operation_id: UUID) -> RegistrationStorageCleanupResult:
        """Delete one discarded registration's content now instead of on the next run."""

        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(StorageWriteIntent.object_kind, StorageWriteIntent.object_key)
                    .join(FileRegistrationOperation, owes_discard_deletion())
                    .where(FileRegistrationOperation.id == operation_id)
                )
            ).all()
        return await self._delete_all(
            [_OwedDeletion(kind, key, operation_id) for kind, key in rows], 0
        )

    async def _expire_quarantines(self) -> int:
        async with self._session_factory() as session:
            expired_ids = (
                await session.scalars(
                    select(FileRegistrationOperation.id)
                    .where(
                        FileRegistrationOperation.status == FileRegistrationStatus.QUARANTINED,
                        FileRegistrationOperation.scanned_at
                        <= func.clock_timestamp() - self._quarantine_retention,
                    )
                    .order_by(FileRegistrationOperation.scanned_at)
                    .limit(self._batch_size)
                )
            ).all()
        expired = 0
        for operation_id in expired_ids:
            try:
                async with self._session_factory() as session:
                    await discard_registration(
                        session,
                        operation_id,
                        project_id=None,
                        actor_user_id=None,
                        may_manage_quarantine=True,
                        reason="The quarantine retention period ended.",
                        action=RegistrationEventAction.QUARANTINE_EXPIRED,
                    )
            except (RegistrationNotEligibleError, RegistrationNotFoundError):
                continue
            expired += 1
        return expired

    async def _claim_due(self) -> list[_OwedDeletion]:
        """Commit a new updated_at on each claimed intent before touching its file.

        As for completed registrations, that timestamp is the durable retry schedule. Setting it
        also restarts the age of an interrupted upload, so a failed deletion waits that long.
        """

        now = func.clock_timestamp()
        async with self._session_factory() as session, session.begin():
            rows = (
                await session.execute(
                    select(StorageWriteIntent, FileRegistrationOperation.id)
                    .outerjoin(FileRegistrationOperation, owes_discard_deletion())
                    .where(
                        or_(
                            and_(
                                FileRegistrationOperation.id.is_not(None),
                                StorageWriteIntent.updated_at <= now - self._retry_delay,
                            ),
                            and_(
                                is_interrupted_upload(),
                                StorageWriteIntent.updated_at <= now - self._abandoned_after,
                            ),
                            # Its deletion was already decided and only has to be finished.
                            and_(
                                is_interrupted_upload(),
                                StorageWriteIntent.state == StorageWriteIntentState.PURGE_PENDING,
                                StorageWriteIntent.updated_at <= now - self._retry_delay,
                            ),
                        )
                    )
                    .order_by(StorageWriteIntent.updated_at, StorageWriteIntent.id)
                    .limit(self._batch_size)
                    .with_for_update(of=StorageWriteIntent, skip_locked=True)
                )
            ).all()
            owed = [
                _OwedDeletion(intent.object_kind, intent.object_key, operation_id)
                for intent, operation_id in rows
            ]
            # An interrupted upload keeps its age until the recheck under the gate has read it.
            scheduled = [intent.id for intent, operation_id in rows if operation_id is not None]
            if scheduled:
                await session.execute(
                    update(StorageWriteIntent)
                    .where(StorageWriteIntent.id.in_(scheduled))
                    .values(updated_at=now)
                )
        return owed

    async def _delete_all(
        self, owed: list[_OwedDeletion], expired: int
    ) -> RegistrationStorageCleanupResult:
        deleted = skipped = failed = 0
        for item in sorted(owed, key=lambda item: _DELETION_ORDER[item.object_kind]):
            try:
                if await self._delete(item):
                    deleted += 1
                else:
                    skipped += 1
            except Exception as error:
                failed += 1
                logger.warning(
                    "Unused registration content could not be deleted and will be retried",
                    extra={
                        "event": "registration_storage_cleanup_failed",
                        "operation_id": str(item.operation_id) if item.operation_id else None,
                        "object_kind": item.object_kind.value,
                        "object_key": item.object_key,
                        **describe_exception(error),
                    },
                )
        return RegistrationStorageCleanupResult(expired, deleted, skipped, failed)

    async def _delete(self, item: _OwedDeletion) -> bool:
        async def before_delete() -> bool:
            incoming_size = (
                await self._staging.incoming_size(item.object_key)
                if item.object_kind == StorageWriteIntentObjectKind.STAGING_READY
                else None
            )
            async with self._session_factory() as session:
                return await self._begin_deletion(session, item, incoming_size)

        async def after_delete() -> None:
            async with self._session_factory() as session:
                await self._finish_deletion(session, item)

        if item.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
            return await self._storage.delete_with_intent(
                item.object_key, before_delete=before_delete, after_delete=after_delete
            )
        delete_staged: Callable[
            [str, Callable[[], Awaitable[bool]], Callable[[], Awaitable[None]]], Awaitable[bool]
        ] = (
            self._staging.delete_ready_with_intent
            if item.object_kind == StorageWriteIntentObjectKind.STAGING_READY
            else self._staging.delete_incoming_with_intent
        )
        return await delete_staged(item.object_key, before_delete, after_delete)

    async def _begin_deletion(
        self, session: AsyncSession, item: _OwedDeletion, incoming_size: int | None
    ) -> bool:
        """Recheck ownership under the gate, then record that the file is being deleted."""

        async with session.begin():
            if item.operation_id is not None:
                status = await session.scalar(
                    select(FileRegistrationOperation.status)
                    .where(FileRegistrationOperation.id == item.operation_id)
                    .with_for_update()
                )
                if status != FileRegistrationStatus.DISCARDED:
                    return False
            conditions = [
                StorageWriteIntent.object_kind == item.object_kind,
                StorageWriteIntent.object_key == item.object_key,
                StorageWriteIntent.state != StorageWriteIntentState.PURGED,
            ]
            if item.operation_id is not None:
                conditions.append(StorageWriteIntent.registration_operation_id == item.operation_id)
            else:
                conditions += [
                    is_interrupted_upload(),
                    or_(
                        StorageWriteIntent.state == StorageWriteIntentState.PURGE_PENDING,
                        StorageWriteIntent.updated_at
                        <= func.clock_timestamp() - self._abandoned_after,
                    ),
                ]
            intent = await session.scalar(
                select(StorageWriteIntent).where(*conditions).with_for_update()
            )
            if intent is None:
                return False
            if item.object_kind == StorageWriteIntentObjectKind.STAGING_READY:
                await account_for_incoming_staging(session, item.object_key, incoming_size)
            if intent.state != StorageWriteIntentState.PURGE_PENDING:
                intent.state = StorageWriteIntentState.PURGE_PENDING
                intent.purge_started_at = func.clock_timestamp()
            await session.flush()
            if item.object_kind in _STAGING_KINDS:
                await lock_staging_accounting(session)
            return True

    @staticmethod
    async def _finish_deletion(session: AsyncSession, item: _OwedDeletion) -> None:
        async with session.begin():
            intent = await session.scalar(
                select(StorageWriteIntent)
                .where(
                    StorageWriteIntent.object_kind == item.object_kind,
                    StorageWriteIntent.object_key == item.object_key,
                )
                .with_for_update()
            )
            if intent is None or intent.state != StorageWriteIntentState.PURGE_PENDING:
                raise RuntimeError("The storage intent changed before its deletion was finished.")
            intent.state = StorageWriteIntentState.PURGED
            intent.purged_at = func.clock_timestamp()
            intent.is_orphan_cleanup = False
            await session.flush()
            if item.object_kind in _STAGING_KINDS:
                await lock_staging_accounting(session)


async def measure_registration_storage_debt(session: AsyncSession) -> int:
    """Count objects of discarded registrations that are not confirmed deleted."""

    return int(
        await session.scalar(
            select(func.count())
            .select_from(StorageWriteIntent)
            .join(FileRegistrationOperation, owes_discard_deletion())
        )
        or 0
    )
