from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.app.core.auth import create_access_token, hash_password
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus, ProjectStatus, WorkspaceRole
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete


@pytest.mark.asyncio
async def test_catalog_authorization_pagination_and_empty_results() -> None:
    settings = get_settings()
    owner_id = uuid4()
    viewer_id = uuid4()
    outsider_id = uuid4()
    other_owner_id = uuid4()
    workspace_id = uuid4()
    other_workspace_id = uuid4()
    active_project_id = uuid4()
    empty_project_id = uuid4()
    archived_project_id = uuid4()
    other_project_id = uuid4()
    file_ids = sorted(uuid4() for _ in range(3))
    other_file_id = uuid4()
    created_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    workspace_ids = [workspace_id, other_workspace_id]
    project_ids = [active_project_id, empty_project_id, archived_project_id, other_project_id]
    file_asset_ids = [*file_ids, other_file_id]
    users = [owner_id, viewer_id, outsider_id, other_owner_id]
    password_hash = hash_password("catalog integration test password")

    try:
        async with AsyncSessionFactory() as setup_session, setup_session.begin():
            setup_session.add_all(
                [
                    User(
                        id=owner_id,
                        email=f"catalog-owner-{owner_id}@example.test",
                        password_hash=password_hash,
                    ),
                    User(
                        id=viewer_id,
                        email=f"catalog-viewer-{viewer_id}@example.test",
                        password_hash=password_hash,
                    ),
                    User(
                        id=outsider_id,
                        email=f"catalog-outsider-{outsider_id}@example.test",
                        password_hash=password_hash,
                    ),
                    User(
                        id=other_owner_id,
                        email=f"catalog-other-{other_owner_id}@example.test",
                        password_hash=password_hash,
                    ),
                    Workspace(id=workspace_id, name=f"Catalog workspace {workspace_id}"),
                    Workspace(id=other_workspace_id, name=f"Other workspace {other_workspace_id}"),
                ]
            )
            await setup_session.flush()
            setup_session.add_all(
                [
                    WorkspaceMembership(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        user_id=owner_id,
                        role=WorkspaceRole.OWNER,
                    ),
                    WorkspaceMembership(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        user_id=viewer_id,
                        role=WorkspaceRole.VIEWER,
                    ),
                    WorkspaceMembership(
                        id=uuid4(),
                        workspace_id=other_workspace_id,
                        user_id=other_owner_id,
                        role=WorkspaceRole.OWNER,
                    ),
                    Project(
                        id=active_project_id,
                        workspace_id=workspace_id,
                        name="Active project",
                        status=ProjectStatus.ACTIVE,
                    ),
                    Project(
                        id=empty_project_id,
                        workspace_id=workspace_id,
                        name="Empty project",
                        status=ProjectStatus.ACTIVE,
                    ),
                    Project(
                        id=archived_project_id,
                        workspace_id=workspace_id,
                        name="Archived project",
                        status=ProjectStatus.ARCHIVED,
                        archived_at=created_at,
                    ),
                    Project(
                        id=other_project_id,
                        workspace_id=other_workspace_id,
                        name="Other project",
                        status=ProjectStatus.ACTIVE,
                    ),
                ]
            )
            await setup_session.flush()
            setup_session.add_all(
                [
                    FileAsset(
                        id=file_id,
                        project_id=active_project_id,
                        original_filename=f"catalog-{index}.pdf",
                        size_bytes=index,
                        sha256=f"{index:064d}",
                        storage_key=f"catalog/{file_id}",
                        status=FileAssetStatus.AVAILABLE,
                        created_at=created_at,
                        updated_at=created_at,
                    )
                    for index, file_id in enumerate(file_ids, start=1)
                ]
                + [
                    FileAsset(
                        id=other_file_id,
                        project_id=other_project_id,
                        original_filename="other-tenant.pdf",
                        size_bytes=1,
                        sha256="f" * 64,
                        storage_key=f"catalog/{other_file_id}",
                        status=FileAssetStatus.AVAILABLE,
                    )
                ]
            )

        owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id, settings)}"}
        viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id, settings)}"}
        outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id, settings)}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauthenticated = await client.get("/workspaces")
            assert unauthenticated.status_code == 401
            assert unauthenticated.json()["error"]["code"] == "unauthorized"
            assert (await client.get(f"/workspaces/{workspace_id}/projects")).status_code == 401
            assert (await client.get(f"/projects/{active_project_id}/files")).status_code == 401

            owner_workspaces = await client.get("/workspaces", headers=owner_headers)
            assert owner_workspaces.status_code == 200
            assert owner_workspaces.json() == {
                "items": [
                    {
                        "id": str(workspace_id),
                        "name": f"Catalog workspace {workspace_id}",
                        "role": WorkspaceRole.OWNER.value,
                    }
                ]
            }
            supplied_user_id = await client.get(
                "/workspaces",
                headers=owner_headers,
                params={"user_id": str(other_owner_id)},
            )
            assert supplied_user_id.json() == owner_workspaces.json()
            assert (await client.get("/workspaces", headers=outsider_headers)).json() == {
                "items": []
            }

            viewer_workspaces = await client.get("/workspaces", headers=viewer_headers)
            assert viewer_workspaces.status_code == 200
            assert viewer_workspaces.json()["items"][0]["role"] == WorkspaceRole.VIEWER.value
            viewer_projects = await client.get(
                f"/workspaces/{workspace_id}/projects",
                headers=viewer_headers,
            )
            assert viewer_projects.status_code == 200
            project_items = viewer_projects.json()["items"]
            assert {item["id"] for item in project_items} == {
                str(active_project_id),
                str(empty_project_id),
                str(archived_project_id),
            }
            assert {item["status"] for item in project_items} == {
                ProjectStatus.ACTIVE.value,
                ProjectStatus.ARCHIVED.value,
            }
            assert set(project_items[0]) == {
                "id",
                "workspace_id",
                "name",
                "description",
                "status",
                "created_at",
                "updated_at",
            }
            empty_projects = await client.get(
                f"/workspaces/{other_workspace_id}/projects",
                headers=owner_headers,
            )
            assert empty_projects.status_code == 404
            outsider_projects = await client.get(
                f"/workspaces/{workspace_id}/projects",
                headers=outsider_headers,
            )
            assert outsider_projects.status_code == 404

            first_page = await client.get(
                f"/projects/{active_project_id}/files",
                headers=viewer_headers,
                params={"limit": 2},
            )
            assert first_page.status_code == 200
            first_page_payload = first_page.json()
            assert first_page_payload["limit"] == 2
            assert [item["id"] for item in first_page_payload["items"]] == [
                str(file_ids[0]),
                str(file_ids[1]),
            ]
            assert set(first_page_payload["items"][0]) == {
                "id",
                "project_id",
                "ingestion_batch_id",
                "registration_operation_id",
                "original_filename",
                "original_extension",
                "declared_media_type",
                "size_bytes",
                "sha256",
                "status",
                "created_at",
                "updated_at",
                "relative_path",
                "detected_format",
                "detected_media_type",
                "file_category",
                "extension_mismatch",
                "scan_status",
                "scan_engine",
                "scan_signature",
                "scanned_at",
            }
            assert first_page_payload["next_after_created_at"] is not None
            assert first_page_payload["next_after_id"] == str(file_ids[1])

            second_page = await client.get(
                f"/projects/{active_project_id}/files",
                headers=owner_headers,
                params={
                    "limit": 2,
                    "after_created_at": first_page_payload["next_after_created_at"],
                    "after_id": first_page_payload["next_after_id"],
                },
            )
            assert second_page.status_code == 200
            second_page_payload = second_page.json()
            assert [item["id"] for item in second_page_payload["items"]] == [str(file_ids[2])]
            assert second_page_payload["next_after_created_at"] is None
            assert second_page_payload["next_after_id"] is None

            empty_file_page = await client.get(
                f"/projects/{empty_project_id}/files",
                headers=owner_headers,
            )
            assert empty_file_page.status_code == 200
            assert empty_file_page.json() == {
                "items": [],
                "limit": 100,
                "next_after_created_at": None,
                "next_after_id": None,
            }
            assert (
                await client.get(
                    f"/projects/{other_project_id}/files",
                    headers=owner_headers,
                )
            ).status_code == 404
            assert (
                await client.get(
                    f"/projects/{active_project_id}/files",
                    headers=outsider_headers,
                )
            ).status_code == 404
            assert (
                await client.get(
                    f"/projects/{active_project_id}/files?after_id={uuid4()}",
                    headers=owner_headers,
                )
            ).status_code == 422
            assert (
                await client.get(
                    f"/projects/{active_project_id}/files?limit=101",
                    headers=owner_headers,
                )
            ).status_code == 422
    finally:
        async with AsyncSessionFactory() as cleanup_session, cleanup_session.begin():
            await cleanup_session.execute(delete(FileAsset).where(FileAsset.id.in_(file_asset_ids)))
            await cleanup_session.execute(delete(Project).where(Project.id.in_(project_ids)))
            await cleanup_session.execute(
                delete(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id.in_(workspace_ids)
                )
            )
            await cleanup_session.execute(delete(Workspace).where(Workspace.id.in_(workspace_ids)))
            await cleanup_session.execute(delete(User).where(User.id.in_(users)))
        await dispose_database_engine()


@pytest.mark.asyncio
async def test_project_creation_is_limited_to_workspace_managers() -> None:
    settings = get_settings()
    workspace_id = uuid4()
    owner_id, admin_id, member_id, viewer_id, outsider_id = [uuid4() for _ in range(5)]
    user_ids = [owner_id, admin_id, member_id, viewer_id, outsider_id]
    password_hash = hash_password("catalog project creation integration test password")
    roles = [
        (owner_id, WorkspaceRole.OWNER),
        (admin_id, WorkspaceRole.ADMIN),
        (member_id, WorkspaceRole.MEMBER),
        (viewer_id, WorkspaceRole.VIEWER),
    ]

    try:
        async with AsyncSessionFactory() as setup_session, setup_session.begin():
            setup_session.add_all(
                [
                    User(
                        id=user_id,
                        email=f"project-create-{user_id}@example.test",
                        password_hash=password_hash,
                    )
                    for user_id in user_ids
                ]
                + [Workspace(id=workspace_id, name=f"Project creation {workspace_id}")]
            )
            await setup_session.flush()
            setup_session.add_all(
                [
                    WorkspaceMembership(
                        workspace_id=workspace_id,
                        user_id=user_id,
                        role=role,
                    )
                    for user_id, role in roles
                ]
            )

        headers = {
            user_id: {
                "Authorization": f"Bearer {create_access_token(user_id, settings)}",
            }
            for user_id in user_ids
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            path = f"/workspaces/{workspace_id}/projects"
            assert (await client.post(path, json={"name": "Ignored"})).status_code == 401

            owner_created = await client.post(
                path,
                headers=headers[owner_id],
                json={"name": "  Local Demo  ", "description": "  Local workspace project  "},
            )
            assert owner_created.status_code == 201
            owner_project = owner_created.json()
            assert owner_project["name"] == "Local Demo"
            assert owner_project["description"] == "Local workspace project"
            assert owner_project["workspace_id"] == str(workspace_id)
            assert owner_project["status"] == ProjectStatus.ACTIVE.value

            admin_created = await client.post(
                path,
                headers=headers[admin_id],
                json={"name": "Admin project"},
            )
            assert admin_created.status_code == 201

            assert (
                await client.post(path, headers=headers[member_id], json={"name": "Member project"})
            ).status_code == 403
            assert (
                await client.post(path, headers=headers[viewer_id], json={"name": "Viewer project"})
            ).status_code == 403
            assert (
                await client.post(
                    path, headers=headers[outsider_id], json={"name": "Outsider project"}
                )
            ).status_code == 404
            assert (
                await client.post(path, headers=headers[owner_id], json={"name": "   "})
            ).status_code == 422

            listed_projects = await client.get(path, headers=headers[owner_id])
            assert listed_projects.status_code == 200
            assert {item["name"] for item in listed_projects.json()["items"]} == {
                "Local Demo",
                "Admin project",
            }
    finally:
        async with AsyncSessionFactory() as cleanup_session, cleanup_session.begin():
            await cleanup_session.execute(
                delete(Project).where(Project.workspace_id == workspace_id)
            )
            await cleanup_session.execute(
                delete(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace_id)
            )
            await cleanup_session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            await cleanup_session.execute(delete(User).where(User.id.in_(user_ids)))
        await dispose_database_engine()
