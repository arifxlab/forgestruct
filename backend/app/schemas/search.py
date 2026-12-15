from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator

ProjectSearchFormat = Literal["pdf", "docx", "xlsx", "csv"]


class ProjectSearchRequest(BaseModel):
    query: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=256),
    ]
    format: ProjectSearchFormat | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 25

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


class ProjectSearchResponse(BaseModel):
    query: str
    format: ProjectSearchFormat | None
    limit: int
    items: list[ProjectSearchItem]
