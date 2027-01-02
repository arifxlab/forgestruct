from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.models.enums import (
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionRepairStatus,
    ReconstructionStage,
    ReconstructionStrategy,
)
from backend.app.services.reconstruction_workflow import (
    normalize_source_path,
    normalize_source_role,
)


class ReconstructionProjectCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=150)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A reconstruction session name cannot be blank.")
        return normalized


class ReconstructionProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    created_by_user_id: UUID
    display_name: str
    created_at: datetime
    updated_at: datetime


class ReconstructionSourceCreate(BaseModel):
    file_asset_id: UUID
    source_path: str = Field(min_length=1, max_length=1024)
    role: str = Field(min_length=1, max_length=64)

    @field_validator("source_path")
    @classmethod
    def validate_source_path(cls, value: str) -> str:
        return normalize_source_path(value)

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        return normalize_source_role(value)


class ReconstructionJobCreate(BaseModel):
    strategy: ReconstructionStrategy
    reconstruction_mode: ReconstructionMode
    sources: list[ReconstructionSourceCreate] = Field(min_length=1, max_length=250)
    ai_repair_enabled: bool = Field(
        default=False,
        description=(
            "Allow one AI-assisted repair of generated files that fail a check. This sends "
            "redacted content of those files to the AI provider of this server."
        ),
    )

    @model_validator(mode="after")
    def ensure_unique_sources(self) -> ReconstructionJobCreate:
        asset_ids = [source.file_asset_id for source in self.sources]
        if len(set(asset_ids)) != len(asset_ids):
            raise ValueError("A source asset may appear only once in the manifest.")
        paths = [source.source_path.casefold() for source in self.sources]
        if len(set(paths)) != len(paths):
            raise ValueError("Source paths must be unique after normalization.")
        return self

    @model_validator(mode="after")
    def ensure_repair_has_output(self) -> ReconstructionJobCreate:
        if self.ai_repair_enabled and self.reconstruction_mode == ReconstructionMode.ANALYSIS_ONLY:
            raise ValueError("An analysis-only run has no output that AI could repair.")
        return self


class ReconstructionJobSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    file_asset_id: UUID
    source_path: str
    role: str
    source_filename: str
    source_sha256: str
    source_size_bytes: int


class ReconstructionJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reconstruction_project_id: UUID
    strategy: ReconstructionStrategy
    reconstruction_mode: ReconstructionMode
    status: ReconstructionJobStatus
    outcome: ReconstructionOutcome | None
    analysis_report_id: UUID | None
    reconstruction_plan_id: UUID | None
    current_stage: ReconstructionStage | None
    source_count: int
    manifest_sha256: str
    recovery_count: int
    ai_repair_enabled: bool
    sources: list[ReconstructionJobSourceResponse]
    checkpoints: list[ReconstructionStageCheckpointResponse]
    created_at: datetime
    updated_at: datetime


class ReconstructionStageCheckpointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reconstruction_job_id: UUID
    stage: ReconstructionStage
    status: ReconstructionCheckpointStatus
    attempt_count: int
    recovery_count: int
    checkpoint_data: dict[str, object] | None
    last_error_code: str | None
    last_error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AnalysisReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reconstruction_job_id: UUID
    revision: int
    source_manifest_sha256: str
    payload: dict[str, object]
    content_sha256: str
    payload_schema_version: int
    canonicalization_version: int
    parent_report_id: UUID | None
    parent_report_revision: int | None
    parent_report_sha256: str | None
    created_at: datetime


class ReconstructionPlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reconstruction_job_id: UUID
    analysis_report_id: UUID
    analysis_report_revision: int
    analysis_report_sha256: str
    revision: int
    source_manifest_sha256: str
    payload: dict[str, object]
    content_sha256: str
    payload_schema_version: int
    canonicalization_version: int
    strategy: ReconstructionStrategy
    created_at: datetime


class ReconstructionAnalysisArtifactsResponse(BaseModel):
    report: AnalysisReportResponse | None
    plan: ReconstructionPlanResponse | None
    plan_report: AnalysisReportResponse | None


class GeneratedProjectRevisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_project_id: UUID
    reconstruction_job_id: UUID
    revision_number: int
    generation_attempt_number: int
    repair_attempt_number: int | None
    supersedes_revision_id: UUID | None
    source_manifest_sha256: str
    analysis_report_id: UUID
    analysis_report_revision: int
    analysis_report_sha256: str
    reconstruction_plan_id: UUID
    reconstruction_plan_revision: int
    reconstruction_plan_sha256: str
    generator_version: str
    toolchain_metadata: dict[str, object]
    file_manifest_sha256: str
    archive_sha256: str
    archive_size_bytes: int
    outcome: ReconstructionOutcome
    limitation_codes: list[str]
    created_at: datetime


class GeneratedProjectValidationResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    generated_project_revision_id: UUID
    validation_attempt_number: int
    profile: str
    profile_version: str
    runtime_version: str
    archive_sha256: str
    input_sha256: str
    status: str
    exit_code: int | None
    cleanup_succeeded: bool
    diagnostics: list[str]
    created_at: datetime


class ReconstructionRepairAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    attempt_number: int
    source_revision_id: UUID
    resulting_revision_id: UUID | None
    status: ReconstructionRepairStatus
    reason_code: str
    triggering_findings: list[str]
    created_at: datetime


class OutputPackageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_project_id: UUID
    reconstruction_job_id: UUID
    generated_project_revision_id: UUID
    source_manifest_sha256: str
    analysis_report_id: UUID
    analysis_report_revision: int
    analysis_report_sha256: str
    reconstruction_plan_id: UUID
    reconstruction_plan_revision: int
    reconstruction_plan_sha256: str
    package_version: str
    package_manifest_sha256: str
    package_sha256: str
    package_size_bytes: int
    validation_result_ids: list[str]
    mandatory_profile_versions: dict[str, str]
    outcome: ReconstructionOutcome
    limitation_codes: list[str]
    created_at: datetime
