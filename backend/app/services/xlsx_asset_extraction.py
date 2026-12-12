import asyncio
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
)
from backend.app.services.xlsx_extraction import (
    XlsxExtractionResult,
    XlsxInputDirectory,
    XlsxResourceLimitError,
    extract_xlsx,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend


async def _copy_asset_to_input_directory(
    storage: StorageBackend,
    storage_key: str,
    destination: Path,
) -> None:
    copy_task = asyncio.create_task(storage.copy_to(storage_key, destination))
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


async def extract_file_asset_xlsx(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> XlsxExtractionResult:
    """Extract an XLSX from an immutable temporary copy of an available asset."""

    async with session.begin():
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))

        if asset is None:
            raise FileAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise FileAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )
        if asset.storage_backend is None or asset.storage_key is None:
            raise FileAssetNotAvailableError("The available file asset has no storage locator.")
        storage_backend_name = asset.storage_backend
        storage_key = asset.storage_key

    effective_settings = settings if settings is not None else get_settings()
    if asset.size_bytes > effective_settings.processing_xlsx_max_input_bytes:
        raise XlsxResourceLimitError(
            "XLSX_INPUT_LIMIT_EXCEEDED",
            "XLSX input exceeds the configured size limit.",
        )
    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    input_directory = XlsxInputDirectory()
    try:
        temporary_xlsx = input_directory.path / "asset.xlsx"
        await _copy_asset_to_input_directory(storage, storage_key, temporary_xlsx)
        return await extract_xlsx(
            temporary_xlsx,
            effective_settings,
            input_directory=input_directory,
        )
    finally:
        input_directory.cleanup_if_caller_owned()
