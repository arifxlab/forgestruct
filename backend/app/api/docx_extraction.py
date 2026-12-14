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
from backend.app.models.docx_extraction import DocxExtraction
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.schemas.extraction_provenance import ExtractionProvenanceResponse
from backend.app.services.processing_operation_admission import (
    DocxExtractionAlreadyExistsError,
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
    admit_docx_extraction,
)

router = APIRouter(tags=["DOCX Extraction"])


class DocxExtractionBlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence_number: int
    block_type: str
    style: str | None
    text: str
    table_data: list[list[str]] | None


class DocxExtractionResponse(ExtractionProvenanceResponse):
    id: UUID
    title: str | None
    subject: str | None
    author: str | None
    keywords: str | None
    comments: str | None
    category: str | None
    content_status: str | None
    identifier: str | None
    language: str | None
    last_modified_by: str | None
    last_printed: str | None
    document_created_at: str | None
    document_modified_at: str | None
    revision: int | None
    version: str | None
    blocks: list[DocxExtractionBlockResponse]


class DocxExtractionOperationResponse(BaseModel):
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
    "/{file_asset_id}/docx-extraction",
    response_model=DocxExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_docx_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocxExtractionOperationResponse:
    """Admit a durable DOCX extraction operation for an available asset."""

    try:
        operation = await admit_docx_extraction(session, file_asset_id)
    except ProcessingAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except (
        ProcessingAssetNotAvailableError,
        DocxExtractionAlreadyExistsError,
        ProcessingOperationAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The DOCX extraction request conflicts with the current file state.",
        ) from None

    return DocxExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/docx-extraction",
    response_model=DocxExtractionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_docx_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocxExtractionResponse:
    """Retrieve previously persisted DOCX extraction results."""

    extraction = await session.scalar(
        select(DocxExtraction)
        .where(DocxExtraction.file_asset_id == file_asset_id)
        .options(selectinload(DocxExtraction.blocks))
    )
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DOCX extraction not found for this file asset.",
        )

    return DocxExtractionResponse.model_validate(extraction)
