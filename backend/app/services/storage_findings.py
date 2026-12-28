"""Record what storage reconciliation found, so that people and monitoring can see it.

Nothing here repairs or deletes anything. A finding is resolved when a later run no longer
confirms it, for example because the volume was mounted again or the file was deleted on purpose.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    StorageFindingKind,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.storage_reconciliation import (
    StorageObjectFinding,
    StorageReconciliationRun,
)
from backend.app.models.storage_write_intent import StorageWriteIntent


@dataclass(frozen=True, slots=True)
class StoredObject:
    backend: str
    object_kind: StorageWriteIntentObjectKind
    object_key: str


@dataclass(frozen=True, slots=True)
class ReconciliationCounts:
    recognized_objects: int
    orphans_recorded: int
    orphans_purged: int
    cleanup_failures: int
    unclassified_paths: int


@dataclass(frozen=True, slots=True)
class FindingPage:
    items: Sequence[StorageObjectFinding]
    total: int


@dataclass(frozen=True, slots=True)
class ReconciliationHealth:
    last_run_age_seconds: float | None
    open_findings: dict[str, int]


async def confirm_missing(
    session: AsyncSession, missing: Collection[StoredObject]
) -> list[StorageObjectFinding]:
    """Keep only objects that the database still expects.

    Call this after checking the filesystem again. An object is published only once its file
    exists, and is marked for deletion before its file is removed, so an absent file that is
    expected both before and after that check is really missing.
    """

    confirmed = []
    for item in missing:
        intent = await session.scalar(
            select(StorageWriteIntent).where(
                StorageWriteIntent.backend == item.backend,
                StorageWriteIntent.object_kind == item.object_kind,
                StorageWriteIntent.object_key == item.object_key,
            )
        )
        asset = None
        if item.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE:
            asset = await session.scalar(
                select(FileAsset).where(
                    FileAsset.storage_backend == item.backend,
                    FileAsset.storage_key == item.object_key,
                    FileAsset.status != FileAssetStatus.DELETED,
                )
            )
        if intent is not None and intent.state != StorageWriteIntentState.PUBLISHED:
            continue
        if intent is None and asset is None:
            continue
        operation_id = intent.registration_operation_id if intent is not None else None
        project_id = asset.project_id if asset is not None else None
        if project_id is None and operation_id is not None:
            project_id = await session.scalar(
                select(FileRegistrationOperation.project_id).where(
                    FileRegistrationOperation.id == operation_id
                )
            )
        confirmed.append(
            StorageObjectFinding(
                kind=StorageFindingKind.MISSING_OBJECT,
                backend=item.backend,
                object_kind=item.object_kind,
                object_key=item.object_key,
                project_id=project_id,
                file_asset_id=asset.id if asset is not None else None,
                registration_operation_id=operation_id,
            )
        )
    return confirmed


async def _record_findings(
    session: AsyncSession,
    kind: StorageFindingKind,
    findings: Sequence[StorageObjectFinding],
    now: datetime,
) -> None:
    """Add or repeat the given findings, and resolve every other open one of this kind."""

    seen: list[UUID] = []
    for finding in findings:
        statement = insert(StorageObjectFinding).values(
            kind=kind,
            backend=finding.backend,
            object_kind=finding.object_kind,
            object_key=finding.object_key,
            project_id=finding.project_id,
            file_asset_id=finding.file_asset_id,
            registration_operation_id=finding.registration_operation_id,
            first_detected_at=now,
            last_detected_at=now,
            occurrence_count=1,
        )
        finding_id = await session.scalar(
            statement.on_conflict_do_update(
                constraint="uq_storage_object_findings_identity",
                set_={
                    "last_detected_at": now,
                    "occurrence_count": StorageObjectFinding.occurrence_count + 1,
                    "resolved_at": None,
                    "updated_at": now,
                },
            ).returning(StorageObjectFinding.id)
        )
        if finding_id is not None:
            seen.append(finding_id)
    await session.execute(
        update(StorageObjectFinding)
        .where(
            StorageObjectFinding.kind == kind,
            StorageObjectFinding.resolved_at.is_(None),
            StorageObjectFinding.id.not_in(seen),
        )
        .values(resolved_at=now, updated_at=now)
    )


async def record_reconciliation(
    session: AsyncSession,
    *,
    started_at: datetime,
    counts: ReconciliationCounts,
    still_missing: Collection[StoredObject],
    cleanup_failures: Collection[StoredObject] | None,
) -> int:
    """Save one finished run; return how many missing objects were confirmed.

    Pass None for cleanup_failures if the run did not attempt any deletion.
    """

    async with session.begin():
        now: datetime = (await session.scalars(select(func.clock_timestamp()))).one()
        missing = await confirm_missing(session, still_missing)
        await _record_findings(session, StorageFindingKind.MISSING_OBJECT, missing, now)
        if cleanup_failures is not None:
            await _record_findings(
                session,
                StorageFindingKind.CLEANUP_FAILED,
                [
                    StorageObjectFinding(
                        backend=item.backend,
                        object_kind=item.object_kind,
                        object_key=item.object_key,
                    )
                    for item in cleanup_failures
                ],
                now,
            )
        session.add(
            StorageReconciliationRun(
                started_at=started_at,
                finished_at=now,
                recognized_objects=counts.recognized_objects,
                orphans_recorded=counts.orphans_recorded,
                orphans_purged=counts.orphans_purged,
                cleanup_failures=counts.cleanup_failures,
                missing_objects=len(missing),
                unclassified_paths=counts.unclassified_paths,
            )
        )
    return len(missing)


async def list_findings(
    session: AsyncSession, *, include_resolved: bool, limit: int, offset: int
) -> FindingPage:
    filters = [] if include_resolved else [StorageObjectFinding.resolved_at.is_(None)]
    total = await session.scalar(
        select(func.count()).select_from(StorageObjectFinding).where(*filters)
    )
    items = await session.scalars(
        select(StorageObjectFinding)
        .where(*filters)
        .order_by(StorageObjectFinding.last_detected_at.desc(), StorageObjectFinding.id)
        .limit(limit)
        .offset(offset)
    )
    return FindingPage(items=items.all(), total=int(total or 0))


async def latest_reconciliation_run(session: AsyncSession) -> StorageReconciliationRun | None:
    run: StorageReconciliationRun | None = await session.scalar(
        select(StorageReconciliationRun)
        .order_by(StorageReconciliationRun.finished_at.desc())
        .limit(1)
    )
    return run


async def measure_reconciliation_health(session: AsyncSession) -> ReconciliationHealth:
    age = await session.scalar(
        select(
            func.extract(
                "epoch",
                func.clock_timestamp() - func.max(StorageReconciliationRun.finished_at),
            )
        )
    )
    rows = await session.execute(
        select(StorageObjectFinding.kind, func.count())
        .where(StorageObjectFinding.resolved_at.is_(None))
        .group_by(StorageObjectFinding.kind)
    )
    open_findings = {kind.value: 0 for kind in StorageFindingKind}
    open_findings |= {kind.value: int(count) for kind, count in rows}
    return ReconciliationHealth(
        last_run_age_seconds=round(float(age), 3) if age is not None else None,
        open_findings=open_findings,
    )
