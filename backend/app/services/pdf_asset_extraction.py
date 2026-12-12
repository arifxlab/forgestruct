import asyncio
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.services.pdf_extraction import PdfExtractionResult, PdfInputDirectory, extract_pdf
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend


class FileAssetNotFoundError(LookupError):
    """Raised when the requested file asset does not exist."""


class FileAssetNotAvailableError(RuntimeError):
    """Raised when a file asset is not ready for extraction."""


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


async def extract_file_asset_pdf(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> PdfExtractionResult:
    """Extract PDF contents for an available asset without exposing its stored path."""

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
    storage = create_storage_backend_for(storage_backend_name, effective_settings)

    with PdfInputDirectory() as input_directory:
        temporary_pdf = input_directory.path / "asset.pdf"
        await _copy_asset_to_input_directory(storage, storage_key, temporary_pdf)
        return await extract_pdf(
            temporary_pdf,
            effective_settings,
            input_directory=input_directory,
        )
