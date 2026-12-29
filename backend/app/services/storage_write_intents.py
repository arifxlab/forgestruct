import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import DEFAULT_STAGING_TOTAL_QUOTA_BYTES
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_storage_quota import ensure_project_storage_capacity
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.services.staging_quota import (
    ensure_staging_storage_capacity,
    lock_staging_accounting,
)

logger = get_logger(__name__)


class StorageWriteIntentError(RuntimeError):
    """Raised when a durable storage write has no usable intent or live lease."""


def _require_idle_session(session: AsyncSession) -> None:
    if session.in_transaction():
        raise RuntimeError("Storage-write intent service requires an idle session.")


async def reserve_registration_staging_intents(
    session: AsyncSession,
    staging_key: str,
    *,
    reserved_bytes: int,
    quota_bytes: int = DEFAULT_STAGING_TOTAL_QUOTA_BYTES,
    backend: str = "local",
) -> None:
    """Commit both staging path identities before the first staging write."""

    if (
        isinstance(reserved_bytes, bool)
        or not isinstance(reserved_bytes, int)
        or reserved_bytes < 0
    ):
        raise ValueError("Reserved staging bytes must be a non-negative integer.")
    _require_idle_session(session)
    async with session.begin():
        existing = (
            await session.scalars(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.backend == backend,
                    StorageWriteIntent.object_key == staging_key,
                    StorageWriteIntent.object_kind.in_(
                        (
                            StorageWriteIntentObjectKind.STAGING_INCOMING,
                            StorageWriteIntentObjectKind.STAGING_READY,
                        )
                    ),
                )
            )
        ).all()
        if existing:
            raise StorageWriteIntentError("Staging object identity has already been reserved.")

        session.add_all(
            StorageWriteIntent(
                backend=backend,
                object_kind=object_kind,
                object_key=staging_key,
                size_bytes=reserved_bytes,
                is_orphan_cleanup=True,
            )
            for object_kind in (
                StorageWriteIntentObjectKind.STAGING_INCOMING,
                StorageWriteIntentObjectKind.STAGING_READY,
            )
        )
        await session.flush()
        await ensure_staging_storage_capacity(
            session,
            additional_bytes=0,
            quota_bytes=quota_bytes,
        )


async def _staging_intents(
    session: AsyncSession,
    staging_key: str,
    *,
    backend: str,
) -> dict[StorageWriteIntentObjectKind, StorageWriteIntent]:
    rows = (
        await session.scalars(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.backend == backend,
                StorageWriteIntent.object_key == staging_key,
                StorageWriteIntent.object_kind.in_(
                    (
                        StorageWriteIntentObjectKind.STAGING_INCOMING,
                        StorageWriteIntentObjectKind.STAGING_READY,
                    )
                ),
            )
            .order_by(StorageWriteIntent.id)
            .with_for_update()
        )
    ).all()
    return {row.object_kind: row for row in rows}


async def lock_staging_owner(
    session: AsyncSession,
    staging_key: str,
    *,
    backend: str = "local",
) -> None:
    """Lock the file, then the registration, that own a ready object.

    File and project deletion lock these before staging intents. Whoever closes a ready intent
    must do the same, or adding an incoming intent could deadlock with a deletion adding it too.
    """

    operation_id = await session.scalar(
        select(StorageWriteIntent.registration_operation_id).where(
            StorageWriteIntent.backend == backend,
            StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
            StorageWriteIntent.object_key == staging_key,
        )
    )
    if operation_id is None:
        return
    await _lock_registered_asset(session, operation_id)
    await session.execute(
        select(FileRegistrationOperation.id)
        .where(FileRegistrationOperation.id == operation_id)
        .with_for_update(read=True, key_share=True)
    )


async def _lock_registered_asset(session: AsyncSession, operation_id: UUID) -> None:
    await session.execute(
        select(FileAsset.id)
        .where(FileAsset.registration_operation_id == operation_id)
        .with_for_update(read=True, key_share=True)
    )


async def account_for_incoming_staging(
    session: AsyncSession,
    staging_key: str,
    incoming_size: int | None,
    *,
    backend: str = "local",
) -> None:
    """Make the incoming intent match the incoming path before its ready intent is closed.

    A pair of hard links counts once, through the ready intent. Once that is purged only an open
    incoming intent keeps a leftover link counted, so both must change in the same transaction.
    The caller holds the staging gate, measured the path under it (None means no file), and
    called lock_staging_owner.
    """

    intents = await _staging_intents(session, staging_key, backend=backend)
    ready = intents.get(StorageWriteIntentObjectKind.STAGING_READY)
    incoming = intents.get(StorageWriteIntentObjectKind.STAGING_INCOMING)
    if ready is None:
        raise StorageWriteIntentError("Ready staging intent is missing.")

    if incoming is None:
        if incoming_size is None and ready.registration_operation_id is None:
            return
        # Without a file this still records that the path was checked.
        incoming = StorageWriteIntent(
            backend=backend,
            object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
            object_key=staging_key,
            state=StorageWriteIntentState.RESERVED,
        )
        session.add(incoming)
    elif incoming.registration_operation_id not in (
        None,
        ready.registration_operation_id,
    ) or incoming.file_asset_id not in (None, ready.file_asset_id):
        raise StorageWriteIntentError("Incoming staging intent belongs to another owner.")

    incoming.registration_operation_id = ready.registration_operation_id
    incoming.file_asset_id = ready.file_asset_id
    incoming.is_orphan_cleanup = ready.is_orphan_cleanup

    if incoming.state == StorageWriteIntentState.PURGE_PENDING:
        # Its deletion is already recorded and stays counted until it finishes.
        if incoming.size_bytes is None:
            incoming.size_bytes = incoming_size
    elif incoming_size is None:
        if incoming.state != StorageWriteIntentState.PURGED:
            incoming.state = StorageWriteIntentState.PURGED
            incoming.purged_at = func.clock_timestamp()
    else:
        if incoming.state == StorageWriteIntentState.PURGED:
            incoming.state = StorageWriteIntentState.RESERVED
            incoming.purged_at = None
        incoming.size_bytes = incoming_size
        if incoming.published_at is None:
            # Operator cleanup measures the age of a completed registration's objects from this.
            incoming.published_at = ready.published_at or func.clock_timestamp()
    await session.flush()


async def mark_registration_staging_writing(
    session: AsyncSession,
    staging_key: str,
    *,
    backend: str = "local",
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intents = await _staging_intents(session, staging_key, backend=backend)
        if len(intents) != 2 or any(
            intent.state != StorageWriteIntentState.RESERVED for intent in intents.values()
        ):
            raise StorageWriteIntentError("Staging intents are not available for a new write.")
        for intent in intents.values():
            intent.state = StorageWriteIntentState.WRITING
            intent.write_started_at = func.clock_timestamp()


@asynccontextmanager
async def keep_staging_upload_active(
    session_factory: async_sessionmaker[AsyncSession],
    staging_key: str,
    *,
    interval_seconds: float,
) -> AsyncIterator[None]:
    """Keep renewing updated_at while a live request still owns this unregistered upload.

    Cleanup treats an upload as interrupted once that timestamp is old. A slow stream or a long
    wait for admission must not look like that, while a dead process stops renewing by itself.
    """

    async def renew_until_cancelled() -> None:
        while True:
            await asyncio.sleep(interval_seconds)
            try:
                async with session_factory() as session:
                    await _renew_staging_activity(session, staging_key)
            except Exception as error:
                logger.warning(
                    "Upload activity could not be renewed and will be tried again",
                    extra={
                        "event": "staging_activity_renewal_failed",
                        "error_code": "staging_activity_renewal_failed",
                        "staging_key": staging_key,
                        **describe_exception(error),
                    },
                )

    renewal = asyncio.create_task(renew_until_cancelled())
    try:
        yield
    finally:
        renewal.cancel()
        # Unlike awaiting the task, this does not hide a cancellation of the request itself.
        await asyncio.wait({renewal})


async def _renew_staging_activity(session: AsyncSession, staging_key: str) -> None:
    # A locked intent is being registered or closed right now, so it needs no renewal. Skipping
    # it also means that a renewal never waits for, or deadlocks with, that transaction.
    active = (
        select(StorageWriteIntent.id)
        .where(
            StorageWriteIntent.object_key == staging_key,
            StorageWriteIntent.object_kind.in_(
                (
                    StorageWriteIntentObjectKind.STAGING_INCOMING,
                    StorageWriteIntentObjectKind.STAGING_READY,
                )
            ),
            StorageWriteIntent.state.in_(
                (StorageWriteIntentState.WRITING, StorageWriteIntentState.PUBLISHED)
            ),
            StorageWriteIntent.registration_operation_id.is_(None),
        )
        .with_for_update(skip_locked=True)
    )
    async with session.begin():
        intent_ids = (await session.scalars(active)).all()
        await session.execute(
            update(StorageWriteIntent)
            .where(StorageWriteIntent.id.in_(intent_ids))
            .values(updated_at=func.clock_timestamp())
        )


async def mark_registration_staging_published(
    session: AsyncSession,
    staging_key: str,
    *,
    size_bytes: int,
    backend: str = "local",
) -> None:
    """Record that a complete staged object exists under its earlier reservation.

    Call this while still holding the staging gate of the write. It also restarts the age by which
    cleanup recognizes interrupted uploads, and cleanup rechecks that age under the same gate.

    The aggregate quota is enforced only when bytes are reserved. Publication cannot add usage,
    because an upload may not exceed its reservation, so a quota that was lowered or became
    unknown since then must not reject content that was already admitted.
    """

    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
        raise ValueError("Published staging size must be a non-negative integer.")
    _require_idle_session(session)
    async with session.begin():
        intents = await _staging_intents(session, staging_key, backend=backend)
        incoming = intents.get(StorageWriteIntentObjectKind.STAGING_INCOMING)
        ready = intents.get(StorageWriteIntentObjectKind.STAGING_READY)
        if ready is None:
            raise StorageWriteIntentError("Staging publication has no reserved object intents.")
        if ready.state in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            raise StorageWriteIntentError("Ready staging intent is already closed.")
        # The worker compares an owned object with its registration, so a changed file is only
        # recorded at its true size here.
        if (
            ready.registration_operation_id is None
            and ready.size_bytes is not None
            and size_bytes > ready.size_bytes
        ):
            raise StorageWriteIntentError("Staged content exceeds its reservation.")

        ready.size_bytes = size_bytes
        if incoming is not None:
            incoming.size_bytes = size_bytes

        if incoming is not None and incoming.state not in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            incoming.state = StorageWriteIntentState.PURGED
            incoming.purged_at = func.clock_timestamp()
        ready.state = StorageWriteIntentState.PUBLISHED
        ready.published_at = func.clock_timestamp()
        await session.flush()
        await lock_staging_accounting(session)


async def settle_registration_staging_cleanup(
    session: AsyncSession,
    staging_key: str,
    *,
    cleanup_succeeded: bool,
    backend: str = "local",
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intents = await _staging_intents(session, staging_key, backend=backend)
        for intent in intents.values():
            if intent.state in (
                StorageWriteIntentState.PURGE_PENDING,
                StorageWriteIntentState.PURGED,
            ):
                continue
            if cleanup_succeeded:
                intent.state = StorageWriteIntentState.PURGED
                intent.purged_at = func.clock_timestamp()
                intent.is_orphan_cleanup = False
            else:
                intent.is_orphan_cleanup = True


async def begin_registration_staging_cleanup(
    session: AsyncSession,
    operation_id: UUID,
    staging_key: str,
    *,
    incoming_size: int | None,
    backend: str = "local",
) -> bool:
    """Record the incoming path, then close the ready intent of a completed registration.

    Return False if the ready copy must not be deleted. If its intent is already purged, the
    incoming path is still recorded, because earlier releases did not check it.
    """

    _require_idle_session(session)
    async with session.begin():
        # Look before locking, so that a completion still being committed is not waited for.
        eligible = await session.scalar(
            select(FileRegistrationOperation.id)
            .join(
                StorageWriteIntent,
                StorageWriteIntent.registration_operation_id == FileRegistrationOperation.id,
                isouter=True,
            )
            .where(
                FileRegistrationOperation.id == operation_id,
                FileRegistrationOperation.staging_key == staging_key,
                or_(
                    FileRegistrationOperation.status == FileRegistrationStatus.COMPLETED,
                    and_(
                        StorageWriteIntent.backend == backend,
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.STAGING_READY,
                        StorageWriteIntent.object_key == staging_key,
                        StorageWriteIntent.state == StorageWriteIntentState.PURGED,
                    ),
                ),
            )
            .limit(1)
        )
        if eligible is None:
            return False

        await _lock_registered_asset(session, operation_id)
        operation = await session.scalar(
            select(FileRegistrationOperation)
            .where(
                FileRegistrationOperation.id == operation_id,
                FileRegistrationOperation.staging_key == staging_key,
            )
            .with_for_update()
        )
        if operation is None:
            return False
        completed = operation.status == FileRegistrationStatus.COMPLETED

        intents = await _staging_intents(session, staging_key, backend=backend)
        ready = intents.get(StorageWriteIntentObjectKind.STAGING_READY)
        if ready is None or ready.registration_operation_id != operation_id:
            if completed:
                raise StorageWriteIntentError("Completed registration has no ready staging intent.")
            return False
        already_purged = ready.state == StorageWriteIntentState.PURGED
        if not already_purged:
            if not completed:
                return False
            if ready.state not in (
                StorageWriteIntentState.PUBLISHED,
                StorageWriteIntentState.PURGE_PENDING,
            ):
                raise StorageWriteIntentError(
                    "Completed registration staging object is not published."
                )

        await account_for_incoming_staging(session, staging_key, incoming_size, backend=backend)
        if ready.state == StorageWriteIntentState.PUBLISHED:
            ready.state = StorageWriteIntentState.PURGE_PENDING
            ready.purge_started_at = func.clock_timestamp()
            await session.flush()
        await lock_staging_accounting(session)
        return not already_purged


async def finish_registration_staging_cleanup(
    session: AsyncSession,
    operation_id: UUID,
    staging_key: str,
    *,
    backend: str = "local",
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.registration_operation_id == operation_id,
                StorageWriteIntent.backend == backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
                StorageWriteIntent.object_key == staging_key,
            )
            .with_for_update()
        )
        if intent is None:
            raise StorageWriteIntentError("Completed registration has no ready staging intent.")
        if intent.state == StorageWriteIntentState.PURGED:
            return
        if intent.state != StorageWriteIntentState.PURGE_PENDING:
            raise StorageWriteIntentError("Staging cleanup intent changed before finalization.")

        intent.state = StorageWriteIntentState.PURGED
        intent.purged_at = func.clock_timestamp()
        await session.flush()
        await lock_staging_accounting(session)


async def begin_registration_storage_write(
    session: AsyncSession,
    claim: RegistrationClaim,
    *,
    require_staging_ready: bool = True,
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intents = (
            await session.scalars(
                select(StorageWriteIntent)
                .where(
                    StorageWriteIntent.registration_operation_id == claim.operation_id,
                    StorageWriteIntent.object_kind.in_(
                        (
                            StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                            StorageWriteIntentObjectKind.STAGING_READY,
                        )
                    ),
                )
                .order_by(StorageWriteIntent.id)
                .with_for_update()
            )
        ).all()
        by_kind = {intent.object_kind: intent for intent in intents}
        persistent = by_kind.get(StorageWriteIntentObjectKind.PERSISTENT_STORAGE)
        ready = by_kind.get(StorageWriteIntentObjectKind.STAGING_READY)
        if persistent is None or (require_staging_ready and ready is None):
            raise StorageWriteIntentError("Registration publication intents are incomplete.")
        if (
            persistent.backend != claim.storage_backend
            or persistent.object_key != claim.storage_key
            or (
                require_staging_ready
                and ready is not None
                and (
                    ready.backend != "local"
                    or ready.object_key != claim.staging_key
                    or ready.state != StorageWriteIntentState.PUBLISHED
                )
            )
            or persistent.state
            in (
                StorageWriteIntentState.PURGE_PENDING,
                StorageWriteIntentState.PURGED,
            )
        ):
            raise StorageWriteIntentError("Registration publication intent is not writable.")

        live_operation_id = await session.scalar(
            select(FileRegistrationOperation.id).where(
                FileRegistrationOperation.id == claim.operation_id,
                FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING,
                FileRegistrationOperation.lease_generation == claim.lease_generation,
                FileRegistrationOperation.lease_owner == claim.lease_owner,
                FileRegistrationOperation.lease_expires_at > func.clock_timestamp(),
            )
        )
        if live_operation_id is None:
            raise StorageWriteIntentError("Registration worker no longer owns its lease.")

        persistent.state = StorageWriteIntentState.WRITING
        persistent.write_started_at = func.clock_timestamp()


async def mark_registration_staging_missing(
    session: AsyncSession,
    staging_key: str,
    *,
    incoming_size: int | None,
    backend: str = "local",
) -> None:
    _require_idle_session(session)
    async with session.begin():
        await lock_staging_owner(session, staging_key, backend=backend)
        await account_for_incoming_staging(session, staging_key, incoming_size, backend=backend)
        intents = await _staging_intents(session, staging_key, backend=backend)
        ready = intents.get(StorageWriteIntentObjectKind.STAGING_READY)
        if ready is None:
            raise StorageWriteIntentError("Ready staging intent is missing.")
        if ready.state not in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            ready.state = StorageWriteIntentState.PURGED
            ready.purged_at = func.clock_timestamp()
            await session.flush()
        await lock_staging_accounting(session)


async def mark_registration_storage_published(
    session: AsyncSession,
    claim: RegistrationClaim,
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.registration_operation_id == claim.operation_id,
                StorageWriteIntent.backend == claim.storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == claim.storage_key,
            )
            .with_for_update()
        )
        if intent is None or intent.state in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            raise StorageWriteIntentError("Registration storage intent is no longer writable.")
        intent.state = StorageWriteIntentState.PUBLISHED
        intent.published_at = func.clock_timestamp()


async def attach_registration_intents(
    session: AsyncSession,
    operation: FileRegistrationOperation,
    asset_id: UUID,
) -> None:
    intents = (
        await session.scalars(
            select(StorageWriteIntent)
            .where(StorageWriteIntent.registration_operation_id == operation.id)
            .order_by(StorageWriteIntent.id)
            .with_for_update()
        )
    ).all()
    by_kind = {intent.object_kind: intent for intent in intents}
    persistent = by_kind.get(StorageWriteIntentObjectKind.PERSISTENT_STORAGE)
    ready = by_kind.get(StorageWriteIntentObjectKind.STAGING_READY)
    incoming = by_kind.get(StorageWriteIntentObjectKind.STAGING_INCOMING)
    if (
        persistent is None
        or ready is None
        or persistent.state != StorageWriteIntentState.PUBLISHED
        or ready.state not in (StorageWriteIntentState.PUBLISHED, StorageWriteIntentState.PURGED)
        or (
            incoming is not None
            and incoming.state != StorageWriteIntentState.PURGED
            # A leftover incoming link stays open once the ready copy is gone.
            and not (
                ready.state == StorageWriteIntentState.PURGED
                and incoming.state == StorageWriteIntentState.RESERVED
            )
        )
    ):
        raise StorageWriteIntentError("Completed registration is missing published object intents.")

    persistent.file_asset_id = asset_id
    ready.file_asset_id = asset_id
    if incoming is not None:
        incoming.file_asset_id = asset_id


async def begin_transformation_storage_write(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    transformation_id: UUID,
    storage_backend: str,
    storage_key: str,
    size_bytes: int,
    quota_bytes: int,
    total_quota_bytes: int,
) -> None:
    _require_idle_session(session)
    async with session.begin():
        project_id = await session.scalar(
            select(XlsxCsvTransformation.project_id).where(
                XlsxCsvTransformation.id == transformation_id
            )
        )
        if project_id is None:
            raise StorageWriteIntentError("Transformation project no longer exists.")
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None:
            raise StorageWriteIntentError("Transformation project no longer exists.")

        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.transformation_id == transformation_id,
                StorageWriteIntent.backend == storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == storage_key,
            )
            .with_for_update()
        )
        if intent is None or intent.state in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            raise StorageWriteIntentError("Transformation output intent is not writable.")

        if intent.size_bytes is None:
            intent.size_bytes = size_bytes
            await session.flush()
            await ensure_project_storage_capacity(
                session,
                project_id=project_id,
                additional_bytes=0,
                quota_bytes=quota_bytes,
                total_quota_bytes=total_quota_bytes,
            )
        elif intent.state == StorageWriteIntentState.RESERVED:
            await ensure_project_storage_capacity(
                session,
                project_id=project_id,
                additional_bytes=size_bytes,
                quota_bytes=quota_bytes,
                total_quota_bytes=total_quota_bytes,
            )
            intent.size_bytes = size_bytes
        elif intent.size_bytes != size_bytes:
            raise StorageWriteIntentError("Transformation output reservation size changed.")

        live_operation_id = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id == claim.file_asset_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
        )
        if live_operation_id is None:
            raise StorageWriteIntentError("Transformation worker no longer owns its lease.")

        intent.state = StorageWriteIntentState.WRITING
        intent.write_started_at = func.clock_timestamp()


async def mark_transformation_storage_published(
    session: AsyncSession,
    *,
    transformation_id: UUID,
    storage_backend: str,
    storage_key: str,
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intent = await session.scalar(
            select(StorageWriteIntent)
            .where(
                StorageWriteIntent.transformation_id == transformation_id,
                StorageWriteIntent.backend == storage_backend,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                StorageWriteIntent.object_key == storage_key,
            )
            .with_for_update()
        )
        if intent is None or intent.state == StorageWriteIntentState.PURGED:
            raise StorageWriteIntentError("Transformation output intent is no longer writable.")
        intent.state = StorageWriteIntentState.PUBLISHED
        intent.published_at = func.clock_timestamp()


async def attach_transformation_output_intent(
    session: AsyncSession,
    *,
    transformation_id: UUID,
    storage_backend: str,
    storage_key: str,
    asset_id: UUID,
) -> None:
    intent = await session.scalar(
        select(StorageWriteIntent)
        .where(
            StorageWriteIntent.transformation_id == transformation_id,
            StorageWriteIntent.backend == storage_backend,
            StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            StorageWriteIntent.object_key == storage_key,
        )
        .with_for_update()
    )
    if intent is None or intent.state in (
        StorageWriteIntentState.PURGE_PENDING,
        StorageWriteIntentState.PURGED,
    ):
        raise StorageWriteIntentError("Transformation output intent is missing or closed.")
    intent.file_asset_id = asset_id
    intent.state = StorageWriteIntentState.PUBLISHED
    intent.published_at = func.clock_timestamp()
