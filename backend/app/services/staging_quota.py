"""Global admission control for durable incoming and ready staging objects."""

from typing import cast

from sqlalchemy import case, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.core.config import DEFAULT_STAGING_TOTAL_QUOTA_BYTES
from backend.app.models.enums import StorageWriteIntentObjectKind, StorageWriteIntentState
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.project_storage_quota import (
    ProjectStorageQuotaError,
    ProjectStorageUsageUnknownError,
)

_STAGING_QUOTA_ADVISORY_LOCK = 4_621_998_705_124


class StagingStorageQuotaExceededError(ProjectStorageQuotaError):
    """Raised when new staging bytes would exceed the global staging quota."""


class StagingStorageUsageUnknownError(ProjectStorageUsageUnknownError):
    """Raised when an existing staging object has no trustworthy size."""


async def ensure_staging_storage_capacity(
    session: AsyncSession,
    *,
    additional_bytes: int,
    quota_bytes: int = DEFAULT_STAGING_TOTAL_QUOTA_BYTES,
) -> None:
    """Serialize staging reservations and count each incoming/ready pair once."""

    if (
        isinstance(additional_bytes, bool)
        or not isinstance(additional_bytes, int)
        or additional_bytes < 0
    ):
        raise ValueError("Additional staging bytes must be a non-negative integer.")
    if isinstance(quota_bytes, bool) or not isinstance(quota_bytes, int) or quota_bytes <= 0:
        raise ValueError("Staging storage quota must be a positive integer.")
    if not session.in_transaction():
        raise RuntimeError("Staging storage quota check requires an active transaction.")
    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Staging quota enforcement requires PostgreSQL advisory locks.")

    await session.execute(select(func.pg_advisory_xact_lock(_STAGING_QUOTA_ADVISORY_LOCK)))

    ready_intent = aliased(StorageWriteIntent)
    active_ready = (
        select(ready_intent.id)
        .where(
            ready_intent.backend == StorageWriteIntent.backend,
            ready_intent.object_key == StorageWriteIntent.object_key,
            ready_intent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
            ready_intent.state != StorageWriteIntentState.PURGED,
        )
        .correlate(StorageWriteIntent)
        .exists()
    )
    ready_usage = select(StorageWriteIntent.size_bytes.label("size_bytes")).where(
        StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
    )
    incoming_only_usage = select(StorageWriteIntent.size_bytes.label("size_bytes")).where(
        StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_INCOMING,
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
        ~active_ready,
    )
    usage_rows = union_all(ready_usage, incoming_only_usage).subquery()
    used_bytes = func.coalesce(func.sum(usage_rows.c.size_bytes), 0)
    unknown_sizes = func.count(case((usage_rows.c.size_bytes.is_(None), 1)))
    used, unknown = (await session.execute(select(used_bytes, unknown_sizes))).one()
    if unknown:
        raise StagingStorageUsageUnknownError(
            "Staging usage cannot be verified until outstanding objects are reconciled."
        )
    if cast(int, used) + additional_bytes > quota_bytes:
        raise StagingStorageQuotaExceededError("The total staging storage quota would be exceeded.")
