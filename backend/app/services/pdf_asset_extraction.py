from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.services.pdf_extraction import PdfExtractionResult, extract_pdf
from backend.app.storage.factory import create_storage_backend_for


class FileAssetNotFoundError(LookupError):
    """Raised when the requested file asset does not exist."""


class FileAssetNotAvailableError(RuntimeError):
    """Raised when a file asset is not ready for extraction."""


async def extract_file_asset_pdf(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> PdfExtractionResult:
    """Extract PDF contents for an available asset without exposing its stored path."""

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id)
        )

        if asset is None:
            raise FileAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise FileAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

    effective_settings = settings if settings is not None else get_settings()
    storage = create_storage_backend_for(asset.storage_backend, effective_settings)

    with TemporaryDirectory() as temporary_directory:
        temporary_pdf = Path(temporary_directory) / "asset.pdf"
        await storage.copy_to(asset.storage_key, temporary_pdf)
        return await extract_pdf(temporary_pdf)
