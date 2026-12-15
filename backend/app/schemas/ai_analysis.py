from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.ai.contracts import AIAnalysisKind, AIAnalysisResult, AIUsageMetadata
from backend.app.models.enums import ProcessingOperationStatus


class AIAnalysisAdmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_type: AIAnalysisKind
    source_file_ids: list[UUID] = Field(min_length=1, max_length=50)


class AIAnalysisSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ordinal: int = Field(ge=0)


class AIAnalysisResponse(BaseModel):
    id: UUID
    project_id: UUID
    operation_id: UUID
    analysis_type: AIAnalysisKind
    status: ProcessingOperationStatus
    attempt_count: int = Field(ge=0)
    last_error_code: str | None
    last_error: str | None
    sources: list[AIAnalysisSource]
    provider: str | None
    model: str | None
    result: AIAnalysisResult | None
    usage: AIUsageMetadata | None
    created_at: datetime
    completed_at: datetime | None


class AIAnalysisPage(BaseModel):
    items: list[AIAnalysisResponse]
    limit: int = Field(ge=1, le=50)
