from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
from backend.app.core.auth import create_access_token, get_auth_db_session, hash_password
from backend.app.core.config import get_settings
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProjectStatus,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_project_search_api_validation_and_project_reader_authorization(
    db_session: AsyncSession,
) -> None:
    owner_id = uuid4()
    viewer_id = uuid4()
    outsider_id = uuid4()
    workspace_a_id = uuid4()
    workspace_b_id = uuid4()
    project_a_id = uuid4()
    project_b_id = uuid4()
    asset_a_id = uuid4()
    asset_b_id = uuid4()
    extraction_a_id = uuid4()
    extraction_b_id = uuid4()
    password_hash = hash_password("project search integration password")

    db_session.add_all(
        [
            User(
                id=owner_id,
                email=f"search-owner-{owner_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=viewer_id,
                email=f"search-viewer-{viewer_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=outsider_id,
                email=f"search-outsider-{outsider_id}@example.test",
                password_hash=password_hash,
            ),
            Workspace(id=workspace_a_id, name=f"Search workspace A {workspace_a_id}"),
            Workspace(id=workspace_b_id, name=f"Search workspace B {workspace_b_id}"),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        [
            Project(
                id=project_a_id,
                workspace_id=workspace_a_id,
                name="Search project A",
                status=ProjectStatus.ACTIVE,
            ),
            Project(
                id=project_b_id,
                workspace_id=workspace_b_id,
                name="Search project B",
                status=ProjectStatus.ACTIVE,
            ),
            WorkspaceMembership(
                workspace_id=workspace_a_id,
                user_id=owner_id,
                role=WorkspaceRole.OWNER,
            ),
            WorkspaceMembership(
                workspace_id=workspace_a_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
            ),
        ]
    )
    await db_session.flush()

    asset_a = FileAsset(
        id=asset_a_id,
        project_id=project_a_id,
        original_filename="project-a.pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    asset_b = FileAsset(
        id=asset_b_id,
        project_id=project_b_id,
        original_filename="project-b.pdf",
        size_bytes=1,
        sha256="b" * 64,
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add_all([asset_a, asset_b])
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtraction(id=extraction_a_id, file_asset_id=asset_a_id, page_count=1),
            PdfExtraction(id=extraction_b_id, file_asset_id=asset_b_id, page_count=1),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtractionPage(
                extraction_id=extraction_a_id,
                page_number=2,
                text="A nebula quartz project A result.",
            ),
            PdfExtractionPage(
                extraction_id=extraction_b_id,
                page_number=9,
                text="A nebula quartz project B secret result.",
            ),
            PdfExtractionPage(
                extraction_id=extraction_a_id,
                page_number=4,
                text="A nebula quartz project A secondary result.",
            ),
        ]
    )
    await db_session.flush()

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    settings = get_settings()
    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id, settings)}"}
    viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id, settings)}"}
    outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id, settings)}"}

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            path_a = f"/projects/{project_a_id}/search"
            path_b = f"/projects/{project_b_id}/search"
            unauthenticated = await client.post(path_a, json={"query": "nebula quartz"})
            assert unauthenticated.status_code == 401

            search_response = await client.post(
                path_a,
                headers=viewer_headers,
                json={"query": " nebula quartz ", "format": "pdf", "limit": 1},
            )
            assert search_response.status_code == 200
            search_payload = search_response.json()
            assert search_payload["query"] == "nebula quartz"
            assert search_payload["format"] == "pdf"
            assert search_payload["limit"] == 1
            assert search_payload["offset"] == 0
            assert search_payload["has_more"] is True
            assert search_payload["next_offset"] == 1
            assert len(search_payload["items"]) == 1
            first_result = search_payload["items"][0]
            assert first_result["file_id"] == str(asset_a_id)
            assert first_result["file_name"] == "project-a.pdf"
            assert first_result["format"] == "pdf"
            assert first_result["location"] in {"Page 2", "Page 4"}
            assert "<b>nebula</b>" in first_result["excerpt"]
            assert first_result["score"] > 0
            assert first_result["extractor_version"] is not None
            assert first_result["extracted_at"] is not None

            next_page = await client.post(
                path_a,
                headers=viewer_headers,
                json={"query": "nebula quartz", "format": "pdf", "limit": 1, "offset": 1},
            )
            assert next_page.status_code == 200
            next_page_payload = next_page.json()
            assert next_page_payload["offset"] == 1
            assert next_page_payload["has_more"] is False
            assert next_page_payload["next_offset"] is None
            assert next_page_payload["items"][0]["location"] != first_result["location"]

            empty_results = await client.post(
                path_a,
                headers=owner_headers,
                json={"query": "not-present"},
            )
            assert empty_results.status_code == 200
            assert empty_results.json()["items"] == []

            boundary_request = await client.post(
                path_a,
                headers=owner_headers,
                json={"query": "x" * 256, "limit": 50},
            )
            assert boundary_request.status_code == 200
            assert boundary_request.json()["limit"] == 50

            invalid_requests = [
                {"query": "   "},
                {"query": "x" * 257},
                {"query": "valid", "format": "exe"},
                {"query": "valid", "limit": 0},
                {"query": "valid", "limit": 51},
                {"query": "valid", "limit": True},
                {"query": "valid", "offset": -1},
                {"query": "valid", "offset": 5001},
                {"query": "valid", "offset": True},
                {"query": "invalid\x00query"},
            ]
            for payload in invalid_requests:
                response = await client.post(path_a, headers=owner_headers, json=payload)
                assert response.status_code == 422, payload

            nonmember_response = await client.post(
                path_a,
                headers=outsider_headers,
                json={"query": "nebula quartz"},
            )
            assert nonmember_response.status_code == 404

            cross_workspace_response = await client.post(
                path_b,
                headers=owner_headers,
                json={"query": "nebula quartz"},
            )
            assert cross_workspace_response.status_code == 404
    finally:
        app.dependency_overrides.pop(get_auth_db_session, None)


@pytest.mark.asyncio
async def test_project_search_api_isolates_projects_within_same_workspace(
    db_session: AsyncSession,
) -> None:
    viewer_id = uuid4()
    workspace_id = uuid4()
    project_a_id = uuid4()
    project_b_id = uuid4()
    asset_a_id = uuid4()
    asset_b_id = uuid4()
    extraction_a_id = uuid4()
    extraction_b_id = uuid4()

    db_session.add_all(
        [
            User(
                id=viewer_id,
                email=f"search-isolation-viewer-{viewer_id}@example.test",
                password_hash=hash_password("project search integration password"),
            ),
            Workspace(id=workspace_id, name=f"Search isolation workspace {workspace_id}"),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        [
            Project(
                id=project_a_id,
                workspace_id=workspace_id,
                name="Search isolation project A",
                status=ProjectStatus.ACTIVE,
            ),
            Project(
                id=project_b_id,
                workspace_id=workspace_id,
                name="Search isolation project B",
                status=ProjectStatus.ACTIVE,
            ),
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
            ),
        ]
    )
    await db_session.flush()

    db_session.add_all(
        [
            FileAsset(
                id=asset_a_id,
                project_id=project_a_id,
                original_filename="isolation-project-a.pdf",
                size_bytes=1,
                sha256="c" * 64,
                storage_key=str(uuid4()),
                status=FileAssetStatus.AVAILABLE,
            ),
            FileAsset(
                id=asset_b_id,
                project_id=project_b_id,
                original_filename="isolation-project-b.pdf",
                size_bytes=1,
                sha256="d" * 64,
                storage_key=str(uuid4()),
                status=FileAssetStatus.AVAILABLE,
            ),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtraction(id=extraction_a_id, file_asset_id=asset_a_id, page_count=1),
            PdfExtraction(id=extraction_b_id, file_asset_id=asset_b_id, page_count=1),
        ]
    )
    await db_session.flush()
    db_session.add_all(
        [
            PdfExtractionPage(
                extraction_id=extraction_a_id,
                page_number=1,
                text="A nebula quartz result from project A.",
            ),
            PdfExtractionPage(
                extraction_id=extraction_b_id,
                page_number=1,
                text="A nebula quartz result from project B.",
            ),
        ]
    )
    await db_session.flush()

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    settings = get_settings()
    viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id, settings)}"}

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                f"/projects/{project_a_id}/search",
                headers=viewer_headers,
                json={"query": "nebula quartz", "format": "pdf"},
            )

        assert response.status_code == 200
        response_body = response.json()
        assert response_body["query"] == "nebula quartz"
        assert response_body["format"] == "pdf"
        assert response_body["limit"] == 25
        assert len(response_body["items"]) == 1
        search_item = response_body["items"][0]
        assert search_item["file_id"] == str(asset_a_id)
        assert search_item["file_name"] == "isolation-project-a.pdf"
        assert search_item["format"] == "pdf"
        assert search_item["location"] == "Page 1"
        assert "<b>nebula</b>" in search_item["excerpt"]
        assert search_item["score"] > 0
        assert search_item["extractor_version"] == "legacy"
        assert search_item["extracted_at"] is not None
        assert all(item["file_id"] != str(asset_b_id) for item in response_body["items"])
    finally:
        app.dependency_overrides.pop(get_auth_db_session, None)
