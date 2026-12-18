import asyncio
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.services.project_inventory import (
    ProjectInventoryLimitError,
    ProjectInventoryResult,
    ProjectInventoryUnsupportedFileError,
    build_project_inventory,
    supported_project_file,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend

PROJECT_INVENTORY_OPERATION_KEY = "project-inventory-v1"


class ProjectInventoryAssetError(Exception):
    """Base exception for project inventory asset admission and reads."""


class ProjectInventoryAssetNotFoundError(ProjectInventoryAssetError):
    """Raised when the requested asset does not exist."""


class ProjectInventoryAssetNotAvailableError(ProjectInventoryAssetError):
    """Raised when the requested asset is not available for inventory."""


async def _copy_stored_asset(
    storage_backend: StorageBackend,
    storage_key: str,
    destination: Path,
) -> None:
    copy_task = asyncio.create_task(storage_backend.copy_to(storage_key, destination))
    try:
        await asyncio.shield(copy_task)
    except asyncio.CancelledError:
        while not copy_task.done():
            try:
                await asyncio.shield(copy_task)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        with suppress(BaseException):
            copy_task.result()
        raise


async def admit_project_inventory(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> ProcessingOperation:
    """Create or return the single durable inventory operation for an asset."""

    if session.in_transaction():
        raise RuntimeError("Project inventory admission requires an inactive session transaction.")

    effective_settings = settings or get_settings()
    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )
        if asset is None:
            raise ProjectInventoryAssetNotFoundError("File asset not found.")
        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProjectInventoryAssetNotAvailableError("File asset is not available.")
        if asset.original_filename is None or not supported_project_file(asset.original_filename):
            raise ProjectInventoryUnsupportedFileError("The uploaded file type is unsupported.")
        if asset.storage_backend is None or asset.storage_key is None or asset.sha256 is None:
            raise ProjectInventoryAssetNotAvailableError(
                "The available file asset has no complete storage metadata."
            )

        is_zip = asset.original_filename.casefold().endswith(".zip")
        size_limit = (
            effective_settings.project_inventory_max_archive_compressed_bytes
            if is_zip
            else effective_settings.project_inventory_max_single_file_bytes
        )
        size_limit = min(size_limit, effective_settings.max_upload_size_bytes)
        if asset.size_bytes > size_limit:
            raise ProjectInventoryLimitError("compressed" if is_zip else "file")

        existing_operation = await session.scalar(
            select(ProcessingOperation).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.PROJECT_INVENTORY,
                ProcessingOperation.operation_key == PROJECT_INVENTORY_OPERATION_KEY,
            )
        )
        if existing_operation is not None:
            return existing_operation

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.PROJECT_INVENTORY,
            operation_key=PROJECT_INVENTORY_OPERATION_KEY,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()
    return operation


async def inventory_file_asset(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
    *,
    deadline_monotonic: float | None = None,
    allow_static_assets: bool = False,
    allow_htm: bool = False,
    capture_text_suffixes: frozenset[str] = frozenset(),
    max_text_file_bytes: int = 0,
    max_total_text_bytes: int = 0,
    capture_all_contents: bool = False,
    max_total_content_bytes: int = 0,
) -> ProjectInventoryResult:
    """Inspect an immutable temporary copy of a registered file asset."""

    async with session.begin():
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))
        if asset is None:
            raise ProjectInventoryAssetNotFoundError("File asset not found.")
        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProjectInventoryAssetNotAvailableError("File asset is not available.")
        if (
            asset.original_filename is None
            or asset.storage_backend is None
            or asset.storage_key is None
            or asset.sha256 is None
        ):
            raise ProjectInventoryAssetNotAvailableError(
                "The available file asset has no complete storage metadata."
            )
        original_filename = asset.original_filename
        storage_backend_name = asset.storage_backend
        storage_key = asset.storage_key
        expected_size_bytes = asset.size_bytes
        expected_sha256 = asset.sha256

    effective_settings = settings or get_settings()
    is_zip = original_filename.casefold().endswith(".zip")
    size_limit = (
        effective_settings.project_inventory_max_archive_compressed_bytes
        if is_zip
        else effective_settings.project_inventory_max_single_file_bytes
    )
    size_limit = min(size_limit, effective_settings.max_upload_size_bytes)
    if expected_size_bytes > size_limit:
        raise ProjectInventoryLimitError("compressed" if is_zip else "file")
    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    with tempfile.TemporaryDirectory(prefix="forgestruct-project-inventory-") as temp_dir:
        source_path = Path(temp_dir) / "source"
        await _copy_stored_asset(storage, storage_key, source_path)
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise ProjectInventoryLimitError("time")
        inventory_task = asyncio.create_task(
            asyncio.to_thread(
                build_project_inventory,
                source_path,
                original_filename=original_filename,
                expected_size_bytes=expected_size_bytes,
                expected_sha256=expected_sha256,
                settings=effective_settings,
                deadline_monotonic=deadline_monotonic,
                allow_static_assets=allow_static_assets,
                allow_htm=allow_htm,
                capture_text_suffixes=capture_text_suffixes,
                max_text_file_bytes=max_text_file_bytes,
                max_total_text_bytes=max_total_text_bytes,
                capture_all_contents=capture_all_contents,
                max_total_content_bytes=max_total_content_bytes,
            )
        )
        try:
            return await asyncio.shield(inventory_task)
        except asyncio.CancelledError:
            while not inventory_task.done():
                try:
                    await asyncio.shield(inventory_task)
                except asyncio.CancelledError:
                    continue
                except BaseException:
                    break
            with suppress(BaseException):
                inventory_task.result()
            raise
