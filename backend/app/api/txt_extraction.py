from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.schemas.extraction_provenance import ExtractionProvenanceResponse
from backend.app.services.processing_operation_admission import (
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
    TxtExtractionAlreadyExistsError,
    admit_txt_extraction,
)
from backend.app.services.txt_extraction import (
    TxtExtractionNotFoundError,
    TxtExtractionNotReadyError,
    get_txt_extraction_page,
)

router = APIRouter(tags=["Text Extraction"])


class TxtExtractionOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class TxtExtractionLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence_number: int
    text: str


class TxtExtractionPageResponse(ExtractionProvenanceResponse):
    id: UUID
    encoding: str
    line_count: int
    character_count: int
    items: list[TxtExtractionLineResponse]
    limit: int
    next_after_sequence: int | None


@router.post(
    "/{file_asset_id}/txt-extraction",
    response_model=TxtExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_txt_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TxtExtractionOperationResponse:
    """Admit a durable plain-text extraction operation for an available asset."""

    try:
        operation = await admit_txt_extraction(session, file_asset_id)
    except ProcessingAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except (
        ProcessingAssetNotAvailableError,
        TxtExtractionAlreadyExistsError,
        ProcessingOperationAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The text extraction request conflicts with the current file state.",
        ) from None

    return TxtExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/txt-extraction",
    response_model=TxtExtractionPageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_txt_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    after_sequence: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> TxtExtractionPageResponse:
    """Return ordered text lines using bounded exclusive keyset pagination."""

    try:
        page = await get_txt_extraction_page(session, file_asset_id, limit, after_sequence)
    except TxtExtractionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Text extraction not found for this file asset.",
        ) from None
    except TxtExtractionNotReadyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Text extraction has not completed successfully.",
        ) from None

    extraction = page.extraction
    return TxtExtractionPageResponse(
        id=extraction.id,
        file_asset_id=extraction.file_asset_id,
        processing_operation_id=extraction.processing_operation_id,
        source_sha256=extraction.source_sha256,
        extractor_version=extraction.extractor_version,
        created_at=extraction.created_at,
        encoding=extraction.encoding,
        line_count=extraction.line_count,
        character_count=extraction.character_count,
        items=[TxtExtractionLineResponse.model_validate(line) for line in page.lines],
        limit=limit,
        next_after_sequence=page.next_after_sequence,
    )
