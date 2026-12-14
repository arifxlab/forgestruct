from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.schemas.extraction_provenance import ExtractionProvenanceResponse
from backend.app.services.processing_operation_admission import (
    PdfExtractionAlreadyExistsError,
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
    admit_pdf_extraction,
)

router = APIRouter(tags=["PDF Extraction"])


class PdfExtractionPageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_number: int
    text: str


class PdfExtractionResponse(ExtractionProvenanceResponse):
    id: UUID
    title: str | None
    author: str | None
    subject: str | None
    creator: str | None
    producer: str | None
    page_count: int
    pages: list[PdfExtractionPageResponse]


class PdfExtractionOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


@router.post(
    "/{file_asset_id}/pdf-extraction",
    response_model=PdfExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_pdf_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PdfExtractionOperationResponse:
    """Admit a durable PDF extraction operation for an available file asset."""

    try:
        operation = await admit_pdf_extraction(session, file_asset_id)
    except ProcessingAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except (
        ProcessingAssetNotAvailableError,
        PdfExtractionAlreadyExistsError,
        ProcessingOperationAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The PDF extraction request conflicts with the current file state.",
        ) from None

    return PdfExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/pdf-extraction",
    response_model=PdfExtractionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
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
