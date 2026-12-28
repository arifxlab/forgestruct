from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_platform_operator
from backend.app.db.session import get_db_session
from backend.app.models.enums import StorageFindingKind, StorageWriteIntentObjectKind
from backend.app.models.user import User
from backend.app.services.storage_findings import latest_reconciliation_run, list_findings

router = APIRouter(tags=["Storage Operations"])


class ReconciliationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    started_at: datetime
    finished_at: datetime
    recognized_objects: int
    orphans_recorded: int
    orphans_purged: int
    cleanup_failures: int
    missing_objects: int
    unclassified_paths: int


class StorageFindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: StorageFindingKind
    object_kind: StorageWriteIntentObjectKind
    object_key: str
    project_id: UUID | None
    file_asset_id: UUID | None
    registration_operation_id: UUID | None
    first_detected_at: datetime
    last_detected_at: datetime
    occurrence_count: int
    resolved_at: datetime | None


class StorageFindingPageResponse(BaseModel):
    last_run: ReconciliationRunResponse | None
    items: list[StorageFindingResponse]
    total: int
    limit: int
    offset: int


@router.get("/findings", response_model=StorageFindingPageResponse)
async def list_storage_findings(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    include_resolved: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> StorageFindingPageResponse:
    """List missing files and failed deletions from storage reconciliation."""

    run = await latest_reconciliation_run(session)
    page = await list_findings(
        session, include_resolved=include_resolved, limit=limit, offset=offset
    )
    return StorageFindingPageResponse(
        last_run=ReconciliationRunResponse.model_validate(run) if run is not None else None,
        items=[StorageFindingResponse.model_validate(item) for item in page.items],
        total=page.total,
        limit=limit,
        offset=offset,
    )
