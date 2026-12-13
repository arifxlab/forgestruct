from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from backend.app.models.enums import ProcessingOperationType


class FileActivityItem(BaseModel):
    source_type: Literal[
        "registration",
        "processing_operation",
        "xlsx_csv_transformation",
    ]
    transformation_identifier: str | None = None
    source_id: UUID
    file_asset_id: UUID
    status: str
    created_at: datetime
    updated_at: datetime
    attempt_count: int
    last_error_code: str | None
    operation_type: ProcessingOperationType | None
    ingestion_batch_id: UUID | None
    processing_operation_id: UUID | None
    processing_created_at: datetime | None
    processing_updated_at: datetime | None
    worksheet_id: UUID | None
    output_file_asset_id: UUID | None


class FileActivityPageResponse(BaseModel):
    items: list[FileActivityItem]
    limit: int
    next_cursor: str | None
