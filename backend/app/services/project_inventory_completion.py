from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project_inventory import ProjectInventory
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionAssetNotAvailableError,
    ProcessingCompletionAssetNotFoundError,
    ProcessingCompletionLeaseLostError,
)
from backend.app.services.project_inventory import ProjectInventoryResult


class ProjectInventoryCompletionAlreadyExistsError(RuntimeError):
    """Raised when an asset already has a persisted project inventory."""


async def complete_project_inventory(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: ProjectInventoryResult,
) -> ProjectInventory:
    """Atomically persist an inventory and complete its currently leased operation."""

    if session.in_transaction():
        raise RuntimeError("Project inventory completion requires an inactive session transaction.")
    if claim.operation_type != ProcessingOperationType.PROJECT_INVENTORY.value:
        raise ValueError("Project inventory completion requires a project inventory claim.")

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == claim.file_asset_id).with_for_update()
        )
        if asset is None:
            raise ProcessingCompletionAssetNotFoundError(
                f"File asset '{claim.file_asset_id}' does not exist."
            )
        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingCompletionAssetNotAvailableError(
                f"File asset '{claim.file_asset_id}' is not available for inventory."
            )

        completed_operation_id = (
            await session.execute(
                update(ProcessingOperation)
                .where(
                    ProcessingOperation.id == claim.operation_id,
                    ProcessingOperation.file_asset_id == claim.file_asset_id,
                    ProcessingOperation.operation_type == ProcessingOperationType.PROJECT_INVENTORY,
                    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                    ProcessingOperation.lease_generation == claim.lease_generation,
                    ProcessingOperation.lease_owner == claim.lease_owner,
                    ProcessingOperation.lease_expires_at > func.clock_timestamp(),
                )
                .values(
                    status=ProcessingOperationStatus.COMPLETED,
                    lease_owner=None,
                    lease_expires_at=None,
                    next_attempt_at=None,
                    last_error_code=None,
                    last_error=None,
                    last_attempt_finished_at=func.clock_timestamp(),
                )
                .returning(ProcessingOperation.id)
            )
        ).scalar_one_or_none()
        if completed_operation_id is None:
            raise ProcessingCompletionLeaseLostError(
                "Processing lease is expired or no longer owned by this worker."
            )

        existing_inventory = await session.scalar(
            select(ProjectInventory.id).where(ProjectInventory.file_asset_id == claim.file_asset_id)
        )
        if existing_inventory is not None:
            raise ProjectInventoryCompletionAlreadyExistsError(
                f"File asset '{claim.file_asset_id}' already has a project inventory."
            )

        inventory = ProjectInventory(
            file_asset_id=claim.file_asset_id,
            processing_operation_id=claim.operation_id,
            source_sha256=result.source_sha256,
            source_format=result.source_format,
            inventory_sha256=result.inventory_sha256,
            file_count=result.file_count,
            total_bytes=result.total_bytes,
            entries=[
                {
                    "path": entry.path,
                    "size_bytes": entry.size_bytes,
                    "sha256": entry.sha256,
                    "file_type": entry.file_type,
                }
                for entry in result.entries
            ],
        )
        session.add(inventory)
        await session.flush()
    return inventory
