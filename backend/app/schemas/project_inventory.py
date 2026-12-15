from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType


class ProjectInventoryOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class ProjectInventoryEntryResponse(BaseModel):
    path: str
    size_bytes: int
    sha256: str
    file_type: str


class ProjectInventoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    processing_operation_id: UUID
    source_sha256: str
    source_format: str
    inventory_sha256: str
    file_count: int
    total_bytes: int
    entries: list[ProjectInventoryEntryResponse]
    created_at: datetime
