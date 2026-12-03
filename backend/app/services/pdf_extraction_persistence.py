from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import (
    PdfExtraction,
    PdfExtractionPage,
)
from backend.app.services.pdf_extraction import PdfExtractionResult


class PdfExtractionPersistenceError(Exception):
    """Base exception for PDF extraction persistence failures."""


class PdfExtractionAssetNotFoundError(PdfExtractionPersistenceError):
    """Raised when the target file asset does not exist."""


class PdfExtractionAssetNotAvailableError(PdfExtractionPersistenceError):
    """Raised when the target file asset is not available."""


class PdfExtractionAlreadyExistsError(PdfExtractionPersistenceError):
    """Raised when the file asset already has a persisted PDF extraction."""


async def persist_pdf_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
    result: PdfExtractionResult,
) -> PdfExtraction:
    """Persist PDF metadata and page text atomically for a file asset.

    This service owns its database transaction. The caller must provide a
    session without an already active transaction.
    """

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset)
            .where(FileAsset.id == file_asset_id)
            .with_for_update()
        )

        if asset is None:
            raise PdfExtractionAssetNotFoundError(
                f"File asset '{file_asset_id}' does not exist."
            )

        if asset.status != FileAssetStatus.AVAILABLE:
            raise PdfExtractionAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

        existing_extraction = await session.scalar(
            select(PdfExtraction.id).where(
                PdfExtraction.file_asset_id == file_asset_id
            )
        )

        if existing_extraction is not None:
            raise PdfExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a PDF extraction."
            )

        extraction = PdfExtraction(
            file_asset_id=file_asset_id,
            title=result.metadata.title,
            author=result.metadata.author,
            subject=result.metadata.subject,
            creator=result.metadata.creator,
            producer=result.metadata.producer,
            page_count=result.page_count,
            pages=[
                PdfExtractionPage(
                    page_number=page.page_number,
                    text=page.text,
                )
                for page in result.pages
            ],
        )

        session.add(extraction)
        await session.flush()

    return extraction
