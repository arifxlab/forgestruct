from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.models.enums import ModernizationOutcome, ModernizationRunStatus


class ModernizationRunCreate(BaseModel):
    reconstruction_job_id: UUID
    input_revision_id: UUID
    acknowledge_partial_baseline: bool = False
    acknowledged_limitation_codes: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("acknowledged_limitation_codes")
    @classmethod
    def normalize_limitation_codes(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value or len(value) > 100 for value in normalized):
            raise ValueError("Limitation codes must be non-empty and at most 100 characters.")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Limitation codes must be unique.")
        return normalized

    @model_validator(mode="after")
    def validate_partial_baseline_acknowledgement(self) -> ModernizationRunCreate:
        if self.acknowledge_partial_baseline != bool(self.acknowledged_limitation_codes):
            raise ValueError(
                "Acknowledging a partial baseline requires its limitation codes, and vice versa."
            )
        return self


class ModernizationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_project_id: UUID
    reconstruction_project_id: UUID
    reconstruction_job_id: UUID
    created_by_user_id: UUID
    input_revision_id: UUID
    input_archive_sha256: str
    input_file_manifest_sha256: str
    source_manifest_sha256: str
    analysis_report_id: UUID
    analysis_report_revision: int
    analysis_report_sha256: str
    reconstruction_plan_id: UUID
    reconstruction_plan_revision: int
    reconstruction_plan_sha256: str
    input_outcome: str
    partial_baseline_acknowledged: bool
    acknowledged_limitation_codes: list[str]
    status: ModernizationRunStatus
    outcome: ModernizationOutcome | None
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class ModernizationPlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    modernization_run_id: UUID
    revision: int
    payload: dict[str, object]
    content_sha256: str
    payload_schema_version: int
    canonicalization_version: int
    analyzer_version: str
    created_at: datetime
