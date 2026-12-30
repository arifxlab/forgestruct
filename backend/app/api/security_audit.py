from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_platform_operator
from backend.app.db.session import get_db_session
from backend.app.models.enums import SecurityAuditAction, SecurityAuditActor, WorkspaceRole
from backend.app.models.user import User
from backend.app.services.security_audit import list_security_audit_events

router = APIRouter(tags=["Security Audit"])


class SecurityAuditEventItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: SecurityAuditAction
    actor_type: SecurityAuditActor
    actor_user_id: UUID | None
    workspace_id: UUID | None
    project_id: UUID | None
    file_asset_id: UUID | None
    target_user_id: UUID | None
    previous_role: WorkspaceRole | None
    new_role: WorkspaceRole | None
    request_id: str | None
    created_at: datetime


class SecurityAuditEventPage(BaseModel):
    items: list[SecurityAuditEventItem]
    total: int
    limit: int
    offset: int


@router.get("/audit-events", response_model=SecurityAuditEventPage)
async def security_audit_events(
    _operator: Annotated[User, Depends(require_platform_operator)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    action: SecurityAuditAction | None = None,
    workspace_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> SecurityAuditEventPage:
    """List authorized security-sensitive changes, newest first."""

    events, total = await list_security_audit_events(
        session,
        action=action,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        limit=limit,
        offset=offset,
    )
    return SecurityAuditEventPage(
        items=[SecurityAuditEventItem.model_validate(event) for event in events],
        total=total,
        limit=limit,
        offset=offset,
    )
