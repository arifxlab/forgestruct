
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.services.pdf_asset_extraction import extract_file_asset_pdf
from backend.app.services.pdf_extraction_persistence import (
    persist_pdf_extraction,
)


async def process_file_asset_pdf(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> PdfExtraction:
    """Extract and persist PDF contents for an available file asset."""

    result = await extract_file_asset_pdf(
        session=session,
        file_asset_id=file_asset_id,
        settings=settings,
    )

    return await persist_pdf_extraction(
        session=session,
        file_asset_id=file_asset_id,
        result=result,
    )
