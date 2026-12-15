from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.app.core.authorization import require_project_reader
from backend.app.models.enums import WorkspaceRole
from backend.app.services.transformation_engine import (
    InvalidTransformationFormatError,
    TransformationCapability,
    TransformationFormat,
)
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY

router = APIRouter(tags=["Transformation Capabilities"])


class TransformationCapabilityResponse(BaseModel):
    identifier: str
    source_format: TransformationFormat
    target_format: TransformationFormat
    output_extension: str
    output_media_type: str

    @classmethod
    def from_capability(
        cls,
        capability: TransformationCapability,
    ) -> "TransformationCapabilityResponse":
        return cls(
            identifier=capability.identifier,
            source_format=capability.source_format,
            target_format=capability.target_format,
            output_extension=capability.output_extension,
            output_media_type=capability.output_media_type,
        )


class TransformationCapabilitiesResponse(BaseModel):
    items: list[TransformationCapabilityResponse]
    source_formats: list[TransformationFormat]
    target_formats: list[TransformationFormat]


@router.get(
    "/projects/{project_id}/transformation-capabilities",
    response_model=TransformationCapabilitiesResponse,
    status_code=status.HTTP_200_OK,
)
async def list_transformation_capabilities(
    project_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_project_reader)],
    source_format: Annotated[str | None, Query()] = None,
    target_format: Annotated[str | None, Query()] = None,
) -> TransformationCapabilitiesResponse:
    try:
        capabilities = XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities(
            source_format=source_format,
            target_format=target_format,
        )
    except InvalidTransformationFormatError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    return TransformationCapabilitiesResponse(
        items=[TransformationCapabilityResponse.from_capability(item) for item in capabilities],
        source_formats=list(dict.fromkeys(item.source_format for item in capabilities)),
        target_formats=list(dict.fromkeys(item.target_format for item in capabilities)),
    )
