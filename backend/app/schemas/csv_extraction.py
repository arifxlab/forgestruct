from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.schemas.extraction_provenance import ExtractionProvenanceResponse


class CsvExtractionOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class CsvExtractionRowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence_number: int
    cells: list[str]


class CsvExtractionPageResponse(ExtractionProvenanceResponse):
    id: UUID
    encoding: str
    delimiter: str
    row_count: int
    column_count: int
    items: list[CsvExtractionRowResponse]
    limit: int
    next_after_sequence: int | None
