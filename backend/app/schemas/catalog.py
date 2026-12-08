from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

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


class ProjectFilePageResponse(BaseModel):
    items: list[FileAssetResponse]
    limit: int
    next_after_created_at: datetime | None
    next_after_id: UUID | None
