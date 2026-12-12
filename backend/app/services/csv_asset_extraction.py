import asyncio
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.services.csv_extraction import (
    CsvExtractionResult,
    CsvResourceLimitError,
    parse_csv,
)
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
)
from backend.app.storage.factory import create_storage_backend_for


async def _await_without_abandoning[T](task: asyncio.Task[T]) -> T:
    try:
        return await asyncio.shield(task)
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


async def extract_file_asset_csv(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> CsvExtractionResult:
    """Parse a bounded CSV from a temporary copy of an available immutable asset."""

    async with session.begin():
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))

        if asset is None:
            raise FileAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise FileAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

        storage_backend_name = asset.storage_backend
        storage_key = asset.storage_key
        asset_size_bytes = asset.size_bytes
        if storage_backend_name is None or storage_key is None:
            raise FileAssetNotAvailableError("The available file asset has no storage locator.")

    effective_settings = settings or get_settings()
    if asset_size_bytes > effective_settings.processing_csv_max_input_bytes:
        raise CsvResourceLimitError(
            "CSV_INPUT_LIMIT_EXCEEDED",
            "CSV input exceeds the configured size limit.",
        )

    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    with tempfile.TemporaryDirectory(prefix="forgestruct-csv-input-") as temporary_directory:
        temporary_csv = Path(temporary_directory) / "asset.csv"
        copy_task = asyncio.create_task(storage.copy_to(storage_key, temporary_csv))
        await _await_without_abandoning(copy_task)

        if temporary_csv.stat().st_size > effective_settings.processing_csv_max_input_bytes:
            raise CsvResourceLimitError(
                "CSV_INPUT_LIMIT_EXCEEDED",
                "CSV input exceeds the configured size limit.",
            )

        parse_task = asyncio.create_task(
            asyncio.to_thread(parse_csv, temporary_csv, effective_settings)
        )
        result = await _await_without_abandoning(parse_task)

    return result
