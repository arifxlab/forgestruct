"""The append-only record of authorized security-sensitive changes."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import normalize_email
from backend.app.core.logging import get_logger
from backend.app.core.request_context import get_request_id
from backend.app.models.enums import SecurityAuditAction, SecurityAuditActor, WorkspaceRole
from backend.app.models.project import Project
from backend.app.models.security_audit_event import SecurityAuditEvent
from backend.app.models.user import User

logger = get_logger(__name__)


def record_user_action(
    session: AsyncSession,
    action: SecurityAuditAction,
    *,
    actor_user_id: UUID,
    workspace_id: UUID | None = None,
    project_id: UUID | None = None,
    file_asset_id: UUID | None = None,
    target_user_id: UUID | None = None,
    previous_role: WorkspaceRole | None = None,
    new_role: WorkspaceRole | None = None,
) -> None:
    """Add the event to the transaction that makes the change, so both commit or neither."""

    session.add(
        SecurityAuditEvent(
            action=action,
            actor_type=SecurityAuditActor.USER,
            actor_user_id=actor_user_id,
            workspace_id=(
                select(Project.workspace_id).where(Project.id == project_id).scalar_subquery()
                if workspace_id is None and project_id is not None
                else workspace_id
            ),
            project_id=project_id,
            file_asset_id=file_asset_id,
            target_user_id=target_user_id,
            previous_role=previous_role,
            new_role=new_role,
            request_id=get_request_id(),
        )
    )


@dataclass(frozen=True, slots=True)
class AdministrationRun:
    """One run of an administration script, and the person it was run by, if they said so."""

    actor_user_id: UUID | None
    run_id: str = field(default_factory=lambda: str(uuid4()))


async def begin_administration(session: AsyncSession, actor_email: str | None) -> AdministrationRun:
    """Identify who runs a script, before it changes anything.

    The name is a statement by someone with access to the server, not a proof: no password is
    checked. A name that is not an active user is refused, so that a typing error is not recorded
    as nobody.
    """

    if not actor_email or not actor_email.strip():
        logger.warning(
            "The audit trail will not name a person: ADMINISTRATION_ACTOR_EMAIL is not set.",
            extra={"event": "administration_actor_missing"},
        )
        return AdministrationRun(actor_user_id=None)
    actor_user_id = await session.scalar(
        select(User.id).where(
            func.lower(User.email) == normalize_email(actor_email), User.is_active.is_(True)
        )
    )
    if actor_user_id is None:
        raise ValueError("ADMINISTRATION_ACTOR_EMAIL does not name an active user.")
    return AdministrationRun(actor_user_id=actor_user_id)


def record_administration(
    session: AsyncSession,
    run: AdministrationRun,
    action: SecurityAuditAction,
    *,
    workspace_id: UUID | None = None,
    target_user_id: UUID | None = None,
    previous_role: WorkspaceRole | None = None,
    new_role: WorkspaceRole | None = None,
) -> None:
    """Record a change by an administration script, in the transaction that makes it."""

    session.add(
        SecurityAuditEvent(
            action=action,
            actor_type=SecurityAuditActor.ADMINISTRATION_SCRIPT,
            actor_user_id=run.actor_user_id,
            request_id=run.run_id,
            workspace_id=workspace_id,
            target_user_id=target_user_id,
            previous_role=previous_role,
            new_role=new_role,
        )
    )


async def list_security_audit_events(
    session: AsyncSession,
    *,
    action: SecurityAuditAction | None,
    workspace_id: UUID | None,
    actor_user_id: UUID | None,
    limit: int,
    offset: int,
) -> tuple[Sequence[SecurityAuditEvent], int]:
    """List events, newest first."""

    predicates = []
    if action is not None:
        predicates.append(SecurityAuditEvent.action == action)
    if workspace_id is not None:
        predicates.append(SecurityAuditEvent.workspace_id == workspace_id)
    if actor_user_id is not None:
        predicates.append(SecurityAuditEvent.actor_user_id == actor_user_id)
    total = await session.scalar(
        select(func.count()).select_from(SecurityAuditEvent).where(*predicates)
    )
    events = await session.scalars(
        select(SecurityAuditEvent)
        .where(*predicates)
        .order_by(SecurityAuditEvent.created_at.desc(), SecurityAuditEvent.id)
        .limit(limit)
        .offset(offset)
    )
    return events.all(), int(total or 0)
