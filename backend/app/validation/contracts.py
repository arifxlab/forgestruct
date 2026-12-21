from __future__ import annotations

from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

_SHA256_PATTERN = r"[a-f0-9]{64}"


class ValidationProfile(StrEnum):
    FRONTEND_MANIFEST = "frontend_manifest"
    JAVASCRIPT_SYNTAX = "javascript_syntax"
    TYPESCRIPT_SYNTAX = "typescript_syntax"
    GENERATED_PROJECT_SECURITY = "generated_project_security"
    GENERATED_PROJECT_TYPECHECK = "generated_project_typecheck"
    GENERATED_PROJECT_BUILD = "generated_project_build"


class ValidationExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class ValidationInputFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    path: Annotated[str, Field(min_length=1, max_length=1024)]
    size_bytes: Annotated[int, Field(ge=0)]
    sha256: Annotated[str, Field(pattern=_SHA256_PATTERN)]


class ValidationExecutionRequest(BaseModel):
    """The complete caller-controlled validation contract; it contains no runtime controls."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    execution_id: UUID
    profile: ValidationProfile
    files: Annotated[tuple[ValidationInputFile, ...], Field(min_length=1, max_length=256)]
    input_sha256: Annotated[str, Field(pattern=_SHA256_PATTERN)]
    source_manifest_sha256: Annotated[str, Field(pattern=_SHA256_PATTERN)]


class ValidationExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    execution_id: UUID
    profile: ValidationProfile
    status: ValidationExecutionStatus
    exit_code: Annotated[int | None, Field(ge=0, le=255)]
    input_sha256: Annotated[str, Field(pattern=_SHA256_PATTERN)]
    source_manifest_sha256: Annotated[str, Field(pattern=_SHA256_PATTERN)]
    profile_version: Annotated[str, Field(min_length=1, max_length=64)]
    runtime_version: Annotated[str, Field(min_length=1, max_length=128)]
    diagnostics: Annotated[tuple[str, ...], Field(max_length=100)] = ()
    cleanup_succeeded: bool

    @model_validator(mode="after")
    def successful_results_require_clean_zero_exit(self) -> ValidationExecutionResult:
        if self.status == ValidationExecutionStatus.SUCCEEDED and (
            self.exit_code != 0 or not self.cleanup_succeeded
        ):
            raise ValueError("A successful validation requires exit code zero and cleanup.")
        return self
