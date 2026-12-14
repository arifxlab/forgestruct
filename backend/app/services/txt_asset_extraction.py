import asyncio
from contextlib import suppress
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
from backend.app.services.txt_extraction import (
    TxtExtractionResult,
    TxtInputDirectory,
    TxtResourceLimitError,
    extract_txt,
)
from backend.app.storage.factory import create_storage_backend_for


async def _copy_without_abandoning(task: asyncio.Task[None]) -> None:
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        with suppress(BaseException):
            task.result()
        raise


async def extract_file_asset_txt(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> TxtExtractionResult:
    """Extract lines from a temporary copy of an available immutable asset."""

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
        asset_size_bytes = asset.size_bytes
        asset_sha256 = asset.sha256
        if asset_sha256 is None:
            raise FileAssetNotAvailableError("The available file asset has no source checksum.")

    effective_settings = settings or get_settings()
    if asset_size_bytes > effective_settings.processing_txt_max_input_bytes:
        raise TxtResourceLimitError(
            "TXT_INPUT_LIMIT_EXCEEDED",
            "Text input exceeds the configured size limit.",
        )

    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    input_directory = TxtInputDirectory()
    try:
        temporary_txt = input_directory.path / "asset.txt"
        await _copy_without_abandoning(
            asyncio.create_task(storage.copy_to(storage_key, temporary_txt))
        )
        if temporary_txt.stat().st_size > effective_settings.processing_txt_max_input_bytes:
            raise TxtResourceLimitError(
                "TXT_INPUT_LIMIT_EXCEEDED",
                "Text input exceeds the configured size limit.",
            )
        return await extract_txt(
            temporary_txt,
            effective_settings,
            input_directory=input_directory,
            expected_size_bytes=asset_size_bytes,
            expected_sha256=asset_sha256,
        )
    finally:
        input_directory.cleanup_if_caller_owned()
