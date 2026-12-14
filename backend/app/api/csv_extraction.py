from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.schemas.csv_extraction import (
    CsvExtractionOperationResponse,
    CsvExtractionPageResponse,
    CsvExtractionRowResponse,
)
from backend.app.services.csv_extraction import (
    CsvExtractionNotFoundError,
    CsvExtractionNotReadyError,
    get_csv_extraction_page,
)
from backend.app.services.csv_extraction_admission import (
    CsvAssetNotAvailableError,
    CsvAssetNotFoundError,
    CsvExtractionAlreadyExistsError,
    admit_csv_extraction,
)

router = APIRouter(tags=["CSV Extraction"])


@router.post(
    "/{file_asset_id}/csv-extraction",
    response_model=CsvExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_csv_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CsvExtractionOperationResponse:
    """Admit a durable CSV extraction operation for an available asset."""

    try:
        operation = await admit_csv_extraction(session, file_asset_id)
    except CsvAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except (
        CsvAssetNotAvailableError,
        CsvExtractionAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The CSV extraction request conflicts with the current file state.",
        ) from None

    return CsvExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/csv-extraction",
    response_model=CsvExtractionPageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_csv_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    after_sequence: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> CsvExtractionPageResponse:
    """Return ordered CSV records using bounded exclusive keyset pagination."""

    try:
        page = await get_csv_extraction_page(
            session,
            file_asset_id,
            limit,
            after_sequence,
        )
    except CsvExtractionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="CSV extraction not found for this file asset.",
        ) from None
    except CsvExtractionNotReadyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="CSV extraction has not completed successfully.",
        ) from None

    extraction = page.extraction
    return CsvExtractionPageResponse(
        id=extraction.id,
        file_asset_id=extraction.file_asset_id,
        processing_operation_id=extraction.processing_operation_id,
        source_sha256=extraction.source_sha256,
        extractor_version=extraction.extractor_version,
        created_at=extraction.created_at,
        encoding=extraction.encoding,
        delimiter=extraction.delimiter,
        row_count=extraction.row_count,
        column_count=extraction.column_count,
        items=[CsvExtractionRowResponse.model_validate(row) for row in page.rows],
        limit=limit,
        next_after_sequence=page.next_after_sequence,
    )
