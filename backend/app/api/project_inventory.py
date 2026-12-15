from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import (
    require_file_asset_writer,
    require_processing_operation_reader,
)
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import get_db_session
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project_inventory import ProjectInventory
from backend.app.schemas.project_inventory import (
    ProjectInventoryOperationResponse,
    ProjectInventoryResponse,
)
from backend.app.services.project_inventory import (
    ProjectInventoryLimitError,
    ProjectInventoryUnsupportedFileError,
)
from backend.app.services.project_inventory_admission import (
    ProjectInventoryAssetNotAvailableError,
    ProjectInventoryAssetNotFoundError,
    admit_project_inventory,
)

router = APIRouter(tags=["Project Inventory"])


@router.post(
    "/files/{file_asset_id}/project-inventory",
    response_model=ProjectInventoryOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def start_project_inventory_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ProjectInventoryOperationResponse:
    """Admit or return the durable project inventory operation for an asset."""

    try:
        operation = await admit_project_inventory(session, file_asset_id, settings)
    except ProjectInventoryAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except ProjectInventoryUnsupportedFileError:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Project inventory supports ZIP archives and recognized software project files.",
        ) from None
    except ProjectInventoryLimitError as error:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"The upload exceeds the configured {error.limit} inventory limit.",
        ) from None
    except ProjectInventoryAssetNotAvailableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The file asset is not available for project inventory.",
        ) from None

    return ProjectInventoryOperationResponse.model_validate(operation)


@router.get(
    "/processing-operations/{operation_id}/project-inventory",
    response_model=ProjectInventoryResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_processing_operation_reader)],
)
async def get_project_inventory_endpoint(
    operation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectInventoryResponse:
    """Return the completed inventory associated with a durable operation."""

    operation = await session.get(ProcessingOperation, operation_id)
    if operation is None or operation.operation_type != ProcessingOperationType.PROJECT_INVENTORY:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project inventory operation not found.",
        )
    if operation.status != ProcessingOperationStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Project inventory is not available until processing completes.",
        )

    inventory = await session.scalar(
        select(ProjectInventory).where(ProjectInventory.processing_operation_id == operation_id)
    )
    if inventory is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The completed operation has no persisted project inventory.",
        )
    return ProjectInventoryResponse.model_validate(inventory)
