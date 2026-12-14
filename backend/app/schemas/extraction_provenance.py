from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ExtractionProvenanceResponse(BaseModel):
    """Common source and processor metadata shared by extraction responses."""

    model_config = ConfigDict(from_attributes=True)

    file_asset_id: UUID
    processing_operation_id: UUID | None
    source_sha256: str | None
    extractor_version: str
    created_at: datetime
