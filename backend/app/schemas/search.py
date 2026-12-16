from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator

ProjectSearchFormat = Literal["pdf", "docx", "xlsx", "csv", "txt"]


class ProjectSearchRequest(BaseModel):
    query: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=256),
    ]
    format: ProjectSearchFormat | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 25
    offset: Annotated[int, Field(strict=True, ge=0, le=5000)] = 0

    @field_validator("query")
    @classmethod
    def reject_null_characters(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Query must not contain null characters.")
        return value


class ProjectSearchItem(BaseModel):
    file_id: UUID
    file_name: str
    format: ProjectSearchFormat
    location: str
    excerpt: Annotated[str, Field(max_length=280)]
    score: Annotated[float, Field(ge=0)]
    extractor_version: str | None
    extracted_at: datetime | None


class ProjectSearchResponse(BaseModel):
    query: str
    format: ProjectSearchFormat | None
    limit: int
    offset: int
    has_more: bool
    next_offset: int | None
    items: list[ProjectSearchItem]
