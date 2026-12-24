"""Project-scoped capacity checks for persistent storage objects."""

from typing import cast
from uuid import UUID

from sqlalchemy import case, func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import DEFAULT_STORAGE_TOTAL_QUOTA_BYTES
from backend.app.models.enums import (
    FileAssetStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import ReconstructionJob, ReconstructionProject
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation


class ProjectStorageQuotaError(RuntimeError):
    """Base error for a project storage capacity check."""


class ProjectStorageQuotaExceededError(ProjectStorageQuotaError):
    """Raised when a new persistent object would exceed the project quota."""


class GlobalStorageQuotaExceededError(ProjectStorageQuotaExceededError):
    """Raised when a new persistent object would exceed the global quota."""


class ProjectStorageUsageUnknownError(ProjectStorageQuotaError):
    """Raised when an existing persistent object has no trustworthy size."""


async def ensure_project_storage_capacity(
    session: AsyncSession,
    *,
    project_id: UUID,
    additional_bytes: int,
    quota_bytes: int,
    total_quota_bytes: int = DEFAULT_STORAGE_TOTAL_QUOTA_BYTES,
) -> None:
    """Lock a project and reserve capacity against assets and outstanding write intents."""

    if (
        isinstance(additional_bytes, bool)
        or not isinstance(additional_bytes, int)
        or additional_bytes < 0
    ):
        raise ValueError("Additional storage bytes must be a non-negative integer.")
    if isinstance(quota_bytes, bool) or not isinstance(quota_bytes, int) or quota_bytes <= 0:
        raise ValueError("Project storage quota must be a positive integer.")
    if (
        isinstance(total_quota_bytes, bool)
        or not isinstance(total_quota_bytes, int)
        or total_quota_bytes <= 0
    ):
        raise ValueError("Total storage quota must be a positive integer.")

    project = await session.scalar(
        select(Project.id).where(Project.id == project_id).with_for_update()
    )
    if project is None:
        raise ProjectStorageQuotaError("The project is unavailable for storage admission.")

    project_assets = select(FileAsset.size_bytes.label("size_bytes")).where(
        FileAsset.project_id == project_id,
        FileAsset.status != FileAssetStatus.DELETED,
    )
    registration_operations = select(FileRegistrationOperation.id).where(
        FileRegistrationOperation.project_id == project_id
    )
    transformations = select(XlsxCsvTransformation.id).where(
        XlsxCsvTransformation.project_id == project_id
    )
    reconstruction_jobs = (
        select(ReconstructionJob.id)
        .join(
            ReconstructionProject,
            ReconstructionJob.reconstruction_project_id == ReconstructionProject.id,
        )
        .where(ReconstructionProject.project_id == project_id)
    )
    deleted_project_assets = select(FileAsset.id).where(
        FileAsset.project_id == project_id,
        FileAsset.status == FileAssetStatus.DELETED,
    )
    project_owned_intent = or_(
        StorageWriteIntent.project_id == project_id,
        StorageWriteIntent.registration_operation_id.in_(registration_operations),
        StorageWriteIntent.transformation_id.in_(transformations),
        StorageWriteIntent.reconstruction_job_id.in_(reconstruction_jobs),
        StorageWriteIntent.file_asset_id.in_(deleted_project_assets),
    )
    intent_has_no_live_asset = or_(
        StorageWriteIntent.file_asset_id.is_(None),
        StorageWriteIntent.file_asset_id.in_(deleted_project_assets),
    )
    pending_intents = select(StorageWriteIntent.size_bytes.label("size_bytes")).where(
        StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
        project_owned_intent,
        intent_has_no_live_asset,
    )
    usage_rows = union_all(project_assets, pending_intents).subquery()
    used_bytes = func.coalesce(func.sum(usage_rows.c.size_bytes), 0)
    unknown_sizes = func.count(case((usage_rows.c.size_bytes.is_(None), 1)))
    used, unknown = (await session.execute(select(used_bytes, unknown_sizes))).one()
    if unknown:
        raise ProjectStorageUsageUnknownError(
            "Project storage usage cannot be verified until outstanding objects are reconciled."
        )
    if cast(int, used) + additional_bytes > quota_bytes:
        raise ProjectStorageQuotaExceededError("The project storage quota would be exceeded.")

    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Total storage quota enforcement requires PostgreSQL advisory locks.")
    await session.execute(select(func.pg_advisory_xact_lock(4_621_998_705_122)))

    all_project_assets = select(FileAsset.size_bytes.label("size_bytes")).where(
        FileAsset.status != FileAssetStatus.DELETED,
    )
    all_deleted_assets = select(FileAsset.id).where(FileAsset.status == FileAssetStatus.DELETED)
    all_pending_intents = select(StorageWriteIntent.size_bytes.label("size_bytes")).where(
        StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        StorageWriteIntent.state != StorageWriteIntentState.PURGED,
        or_(
            StorageWriteIntent.file_asset_id.is_(None),
            StorageWriteIntent.file_asset_id.in_(all_deleted_assets),
        ),
    )
    all_usage_rows = union_all(all_project_assets, all_pending_intents).subquery()
    all_used_bytes = func.coalesce(func.sum(all_usage_rows.c.size_bytes), 0)
    all_unknown_sizes = func.count(case((all_usage_rows.c.size_bytes.is_(None), 1)))
    all_used, all_unknown = (await session.execute(select(all_used_bytes, all_unknown_sizes))).one()
    if all_unknown:
        raise ProjectStorageUsageUnknownError(
            "Total persistent storage usage cannot be verified until objects are reconciled."
        )
    if cast(int, all_used) + additional_bytes > total_quota_bytes:
        raise GlobalStorageQuotaExceededError("The total storage quota would be exceeded.")
