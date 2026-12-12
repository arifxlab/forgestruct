from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from backend.app.models.enums import ProjectStatus, WorkspaceRole
from backend.app.schemas.file_assets import FileAssetResponse


class WorkspaceSummary(BaseModel):
    id: UUID
    name: str
    role: WorkspaceRole


class WorkspaceListResponse(BaseModel):
    items: list[WorkspaceSummary]


class ProjectSummary(BaseModel):
    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime


class ProjectListResponse(BaseModel):
    items: list[ProjectSummary]


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def normalize_project_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Project name cannot be blank.")
        return value

    @field_validator("description")
    @classmethod
    def normalize_project_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ProjectFilePageResponse(BaseModel):
    items: list[FileAssetResponse]
    limit: int
    next_after_created_at: datetime | None
    next_after_id: UUID | None
