from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.db.session import get_db_session
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
)
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    PdfExtractionError,
    UnsupportedDocumentFormatError,
)
from backend.app.services.pdf_extraction_persistence import (
    PdfExtractionAlreadyExistsError,
)
from backend.app.services.pdf_processing import process_file_asset_pdf

router = APIRouter(tags=["PDF Extraction"])


class PdfExtractionPageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_number: int
    text: str


class PdfExtractionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    title: str | None
    author: str | None
    subject: str | None
    creator: str | None
    producer: str | None
    page_count: int
    pages: list[PdfExtractionPageResponse]


@router.post(
    "/{file_asset_id}/pdf-extraction",
    response_model=PdfExtractionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def extract_file_asset_pdf_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PdfExtractionResponse:
    """Extract and persist text and metadata from an available PDF asset."""

    try:
        extraction = await process_file_asset_pdf(session, file_asset_id)
    except FileAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except FileAssetNotAvailableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File asset is not available for processing.",
        ) from None
    except PdfExtractionAlreadyExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="PDF extraction already exists for this file asset.",
        ) from None
    except UnsupportedDocumentFormatError:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="The file content is not a supported PDF document.",
        ) from None
    except (InvalidPdfError, EncryptedPdfError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The PDF document is invalid or encrypted.",
        ) from None
    except PdfExtractionError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="PDF extraction failed.",
        ) from None

    return PdfExtractionResponse.model_validate(extraction)


@router.get(
    "/{file_asset_id}/pdf-extraction",
    response_model=PdfExtractionResponse,
    status_code=status.HTTP_200_OK,
)
async def get_file_asset_pdf_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PdfExtractionResponse:
    """Retrieve previously persisted PDF extraction results."""

    extraction = await session.scalar(
        select(PdfExtraction)
        .where(PdfExtraction.file_asset_id == file_asset_id)
        .options(selectinload(PdfExtraction.pages))
    )
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF extraction not found for this file asset.",
        )

    return PdfExtractionResponse.model_validate(extraction)
