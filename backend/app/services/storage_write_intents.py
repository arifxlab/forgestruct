from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import DEFAULT_STAGING_TOTAL_QUOTA_BYTES
from backend.app.models.enums import (
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_storage_quota import ensure_project_storage_capacity
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.services.staging_quota import ensure_staging_storage_capacity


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


async def mark_registration_staging_published(
    session: AsyncSession,
    staging_key: str,
    *,
    size_bytes: int,
    quota_bytes: int = DEFAULT_STAGING_TOTAL_QUOTA_BYTES,
    backend: str = "local",
) -> None:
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
        await ensure_staging_storage_capacity(
            session,
            additional_bytes=0,
            quota_bytes=quota_bytes,
        )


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
    backend: str = "local",
) -> bool:
    _require_idle_session(session)
    async with session.begin():
        operation = await session.scalar(
            select(FileRegistrationOperation)
            .where(
                FileRegistrationOperation.id == operation_id,
                FileRegistrationOperation.staging_key == staging_key,
                FileRegistrationOperation.status == FileRegistrationStatus.COMPLETED,
            )
            .with_for_update()
        )
        if operation is None:
            return False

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
            return False
        if intent.state == StorageWriteIntentState.PURGE_PENDING:
            return True
        if intent.state != StorageWriteIntentState.PUBLISHED:
            raise StorageWriteIntentError("Completed registration staging object is not published.")

        intent.state = StorageWriteIntentState.PURGE_PENDING
        intent.purge_started_at = func.clock_timestamp()
        return True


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
    backend: str = "local",
) -> None:
    _require_idle_session(session)
    async with session.begin():
        intents = await _staging_intents(session, staging_key, backend=backend)
        ready = intents.get(StorageWriteIntentObjectKind.STAGING_READY)
        if ready is None:
            raise StorageWriteIntentError("Ready staging intent is missing.")
        if ready.state in (
            StorageWriteIntentState.PURGE_PENDING,
            StorageWriteIntentState.PURGED,
        ):
            return
        ready.state = StorageWriteIntentState.PURGED
        ready.purged_at = func.clock_timestamp()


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
        or (incoming is not None and incoming.state != StorageWriteIntentState.PURGED)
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
