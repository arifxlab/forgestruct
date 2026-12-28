from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from backend.app.models.enums import FileAssetStatus, MalwareScanStatus


class FileInspectionFields(BaseModel):
    """What the content itself showed. A null format means that it was never inspected."""

    relative_path: str | None
    detected_format: str | None
    detected_media_type: str | None
    file_category: str | None
    extension_mismatch: bool | None
    scan_status: MalwareScanStatus
    scan_engine: str | None
    scan_signature: str | None
    scanned_at: datetime | None


class FileAssetResponse(FileInspectionFields):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    ingestion_batch_id: UUID | None
    registration_operation_id: UUID | None
    original_filename: str
    original_extension: str | None
    declared_media_type: str | None
    size_bytes: int
    sha256: str
    status: FileAssetStatus
    created_at: datetime
    updated_at: datetime
