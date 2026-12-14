from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.schemas.extraction_provenance import ExtractionProvenanceResponse
from backend.app.services.processing_operation_admission import (
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
    UnsupportedXlsxAssetFormatError,
    XlsxAssetInputLimitError,
    XlsxExtractionAlreadyExistsError,
    admit_xlsx_extraction,
)

router = APIRouter(tags=["XLSX Extraction"])


class XlsxExtractionWorksheetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ordinal: int
    name: str
    visibility: str
    min_row: int | None
    max_row: int | None
    min_column: int | None
    max_column: int | None


class XlsxExtractionResponse(ExtractionProvenanceResponse):
    id: UUID
    title: str | None
    creator: str | None
    workbook_created_at: str | None
    workbook_modified_at: str | None
    date_system: str
    worksheets: list[XlsxExtractionWorksheetResponse]


class XlsxExtractionOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class XlsxExtractionCellResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row_index: int
    column_index: int
    coordinate: str
    value_type: str
    value: Any | None
    formula: str | None
    cached_value_type: str | None
    cached_value: Any | None


class XlsxExtractionCellPageResponse(BaseModel):
    items: list[XlsxExtractionCellResponse]
    limit: int
    next_after_row: int | None
    next_after_column: int | None


@router.post(
    "/{file_asset_id}/xlsx-extraction",
    response_model=XlsxExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_xlsx_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> XlsxExtractionOperationResponse:
    """Admit a durable XLSX extraction operation for an available asset."""

    try:
        operation = await admit_xlsx_extraction(session, file_asset_id, settings)
    except ProcessingAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except UnsupportedXlsxAssetFormatError:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="The file asset is not a supported XLSX workbook.",
        ) from None
    except XlsxAssetInputLimitError:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="The file asset exceeds the configured XLSX input limit.",
        ) from None
    except (
        ProcessingAssetNotAvailableError,
        XlsxExtractionAlreadyExistsError,
        ProcessingOperationAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The XLSX extraction request conflicts with the current file state.",
        ) from None

    return XlsxExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/xlsx-extraction",
    response_model=XlsxExtractionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_xlsx_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> XlsxExtractionResponse:
    """Retrieve workbook and ordered worksheet metadata without cell payloads."""

    extraction = await session.scalar(
        select(XlsxExtraction)
        .where(XlsxExtraction.file_asset_id == file_asset_id)
        .options(selectinload(XlsxExtraction.worksheets))
    )
    if extraction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="XLSX extraction not found for this file asset.",
        )
    return XlsxExtractionResponse.model_validate(extraction)


@router.get(
    "/{file_asset_id}/xlsx-extraction/worksheets/{worksheet_id}/cells",
    response_model=XlsxExtractionCellPageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_xlsx_worksheet_cells_endpoint(
    file_asset_id: UUID,
    worksheet_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    after_row: Annotated[int | None, Query(gt=0)] = None,
    after_column: Annotated[int | None, Query(gt=0)] = None,
) -> XlsxExtractionCellPageResponse:
    """Return cells in stable row/column order using a bounded keyset page."""

    if (after_row is None) != (after_column is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Both after_row and after_column must be provided together.",
        )

    worksheet_exists = await session.scalar(
        select(XlsxExtractionWorksheet.id)
        .join(XlsxExtraction, XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id)
        .where(
            XlsxExtractionWorksheet.id == worksheet_id,
            XlsxExtraction.file_asset_id == file_asset_id,
        )
    )
    if worksheet_exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="XLSX worksheet not found for this file asset.",
        )

    statement = (
        select(XlsxExtractionCell)
        .join(
            XlsxExtractionWorksheet,
            XlsxExtractionWorksheet.id == XlsxExtractionCell.worksheet_id,
        )
        .join(XlsxExtraction, XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id)
        .where(
            XlsxExtractionWorksheet.id == worksheet_id,
            XlsxExtraction.file_asset_id == file_asset_id,
        )
    )
    if after_row is not None and after_column is not None:
        statement = statement.where(
            or_(
                XlsxExtractionCell.row_index > after_row,
                (XlsxExtractionCell.row_index == after_row)
                & (XlsxExtractionCell.column_index > after_column),
            )
        )

    cells = list(
        (
            await session.scalars(
                statement.order_by(
                    XlsxExtractionCell.row_index,
                    XlsxExtractionCell.column_index,
                ).limit(limit + 1)
            )
        ).all()
    )
    has_more = len(cells) > limit
    items = cells[:limit]
    next_row = items[-1].row_index if has_more and items else None
    next_column = items[-1].column_index if has_more and items else None
    return XlsxExtractionCellPageResponse(
        items=[XlsxExtractionCellResponse.model_validate(cell) for cell in items],
        limit=limit,
        next_after_row=next_row,
        next_after_column=next_column,
    )
