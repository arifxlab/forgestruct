from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import FileAssetStatus, WorkspaceRole
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership


@dataclass(frozen=True, slots=True)
class ProjectFilePage:
    items: list[FileAsset]
    next_after_created_at: datetime | None
    next_after_id: UUID | None


async def list_user_workspaces(
    session: AsyncSession,
    user_id: UUID,
) -> list[tuple[Workspace, WorkspaceRole]]:
    rows = await session.execute(
        select(Workspace, WorkspaceMembership.role)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .where(WorkspaceMembership.user_id == user_id)
        .order_by(Workspace.name, Workspace.id)
    )
    return list(rows.all())


async def list_workspace_projects(
    session: AsyncSession,
    workspace_id: UUID,
) -> list[Project]:
    projects = await session.scalars(
        select(Project)
        .where(Project.workspace_id == workspace_id)
        .order_by(Project.name, Project.id)
    )
    return list(projects.all())


async def list_project_files(
    session: AsyncSession,
    project_id: UUID,
    *,
    limit: int,
    after_created_at: datetime | None = None,
    after_id: UUID | None = None,
) -> ProjectFilePage:
    statement = select(FileAsset).where(
        FileAsset.project_id == project_id,
        FileAsset.status != FileAssetStatus.DELETED,
    )
    if after_created_at is not None and after_id is not None:
        statement = statement.where(
            or_(
                FileAsset.created_at > after_created_at,
                and_(FileAsset.created_at == after_created_at, FileAsset.id > after_id),
            )
        )

    statement = statement.order_by(FileAsset.created_at, FileAsset.id).limit(limit + 1)
    rows = list((await session.scalars(statement)).all())
    has_more = len(rows) > limit
    items = rows[:limit]
    last_item = items[-1] if has_more and items else None
    return ProjectFilePage(
        items=items,
        next_after_created_at=last_item.created_at if last_item else None,
        next_after_id=last_item.id if last_item else None,
    )
