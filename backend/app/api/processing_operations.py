from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_processing_operation_reader
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation

router = APIRouter(tags=["Processing Operations"])


class ProcessingOperationResponse(BaseModel):
    """Public representation of a durable processing operation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID | None = None
    project_id: UUID | None = None
    reconstruction_job_id: UUID | None = None
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


@router.get(
    "/{operation_id}",
    response_model=ProcessingOperationResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_processing_operation_reader)],
)
async def get_processing_operation_endpoint(
    operation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProcessingOperationResponse:
    """Retrieve the public status of a durable processing operation."""

    operation = await session.get(ProcessingOperation, operation_id)
    if operation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Processing operation not found.",
        )
    return ProcessingOperationResponse.model_validate(operation)
