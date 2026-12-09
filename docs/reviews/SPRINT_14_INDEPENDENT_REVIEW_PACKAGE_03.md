# Sprint 14 Independent Review Package — 3 of 5

## Backend integration test

### `tests/integration/test_file_activity_api_integration.py` — complete new test file

```python
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import create_access_token, get_auth_db_session, hash_password
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction, XlsxExtractionWorksheet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_file_activity_authorization_sources_ordering_and_pagination(
    db_session: AsyncSession,
) -> None:
    owner_id = uuid4()
    viewer_id = uuid4()
    outsider_id = uuid4()
    workspace_id = uuid4()
    project_id = uuid4()
    file_asset_id = uuid4()
    empty_file_asset_id = uuid4()
    registration_id = uuid4()
    tied_processing_ids = [uuid4(), uuid4()]
    newest_processing_id = uuid4()
    transformation_id = uuid4()
    transformation_processing_id = uuid4()
    extraction_id = uuid4()
    worksheet_id = uuid4()
    timestamp = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    password_hash = hash_password("file activity integration test password")

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    db_session.add_all(
        [
            User(
                id=owner_id,
                email=f"activity-owner-{owner_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=viewer_id,
                email=f"activity-viewer-{viewer_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=outsider_id,
                email=f"activity-outsider-{outsider_id}@example.test",
                password_hash=password_hash,
            ),
            Workspace(id=workspace_id, name=f"Activity workspace {workspace_id}"),
        ]
    )
    await db_session.flush()
    project = Project(
        id=project_id,
        workspace_id=workspace_id,
        name="Activity project",
        status=ProjectStatus.ACTIVE,
    )
    registration = FileRegistrationOperation(
        id=registration_id,
        project_id=project_id,
        status=FileRegistrationStatus.NEEDS_ATTENTION,
        idempotency_key=f"activity-{uuid4()}",
        request_fingerprint="a" * 64,
        staging_key=str(uuid4()),
        original_filename="activity.xlsx",
        size_bytes=1,
        sha256="b" * 64,
        storage_key=str(uuid4()),
        attempt_count=2,
        last_error_code="SAFE_REGISTRATION_CODE",
        last_error="must not be returned",
        created_at=timestamp,
        updated_at=timestamp + timedelta(days=5),
    )
    source_asset = FileAsset(
        id=file_asset_id,
        project_id=project_id,
        registration_operation_id=registration_id,
        original_filename="activity.xlsx",
        size_bytes=1,
        sha256="c" * 64,
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    empty_asset = FileAsset(
        id=empty_file_asset_id,
        project_id=project_id,
        original_filename="empty.pdf",
        size_bytes=1,
        sha256="d" * 64,
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    tied_operations = [
        ProcessingOperation(
            id=operation_id,
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.PDF_EXTRACTION,
            operation_key=f"activity-{operation_id}",
            status=ProcessingOperationStatus.FAILED,
            attempt_count=index + 1,
            last_error_code=f"SAFE_PROCESSING_CODE_{index}",
            last_error="must not be returned",
            created_at=timestamp,
            updated_at=timestamp + timedelta(days=10),
        )
        for index, operation_id in enumerate(tied_processing_ids)
    ]
    newest_operation = ProcessingOperation(
        id=newest_processing_id,
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.DOCX_EXTRACTION,
        status=ProcessingOperationStatus.COMPLETED,
        attempt_count=1,
        created_at=timestamp + timedelta(days=1),
        updated_at=timestamp + timedelta(days=20),
    )
    transformation_operation = ProcessingOperation(
        id=transformation_processing_id,
        file_asset_id=file_asset_id,
        operation_type=ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
        status=ProcessingOperationStatus.COMPLETED,
        attempt_count=3,
        last_error_code="SAFE_TRANSFORMATION_CODE",
        created_at=timestamp - timedelta(days=2),
        updated_at=timestamp + timedelta(days=7),
    )
    extraction = XlsxExtraction(
        id=extraction_id,
        file_asset_id=file_asset_id,
        date_system="1900",
    )
    worksheet = XlsxExtractionWorksheet(
        id=worksheet_id,
        extraction_id=extraction_id,
        ordinal=0,
        name="Activity sheet",
        visibility="visible",
    )
    transformation = XlsxCsvTransformation(
        id=transformation_id,
        project_id=project_id,
        source_file_asset_id=file_asset_id,
        worksheet_id=worksheet_id,
        processing_operation_id=transformation_processing_id,
        idempotency_key=f"activity-{uuid4()}",
        created_at=timestamp,
        updated_at=timestamp + timedelta(days=3),
    )
    db_session.add_all(
        [
            project,
            registration,
            source_asset,
            empty_asset,
            *tied_operations,
            newest_operation,
            transformation_operation,
            extraction,
            worksheet,
            transformation,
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
        ]
    )
    await db_session.flush()

    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id)}"}
    viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id)}"}
    outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id)}"}
    activity_query_count = 0

    def count_activity_query(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        nonlocal activity_query_count
        if "UNION ALL" in statement.upper():
            activity_query_count += 1

    connection = db_session.bind
    assert connection is not None
    event_target = connection.sync_engine
    event.listen(event_target, "before_cursor_execute", count_activity_query)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            empty_response = await client.get(
                f"/files/{empty_file_asset_id}/activity",
                headers=viewer_headers,
            )
            assert empty_response.status_code == 200
            assert empty_response.json() == {"items": [], "limit": 50, "next_cursor": None}

            first_page = await client.get(
                f"/files/{file_asset_id}/activity",
                headers=viewer_headers,
                params={"limit": 2},
            )
            assert first_page.status_code == 200
            first_page_payload = first_page.json()
            assert first_page_payload["limit"] == 2
            assert len(first_page_payload["items"]) == 2
            assert first_page_payload["next_cursor"]

            all_items = list(first_page_payload["items"])
            next_cursor = first_page_payload["next_cursor"]
            while next_cursor is not None:
                page = await client.get(
                    f"/files/{file_asset_id}/activity",
                    headers=owner_headers,
                    params={"limit": 2, "cursor": next_cursor},
                )
                assert page.status_code == 200
                payload = page.json()
                all_items.extend(payload["items"])
                next_cursor = payload["next_cursor"]

            assert len(all_items) == 5
            assert len({item["source_id"] for item in all_items}) == len(all_items)
            expected_order = sorted(
                [
                    (timestamp + timedelta(days=1), "processing_operation", newest_processing_id),
                    (timestamp, "registration", registration_id),
                    (timestamp, "processing_operation", tied_processing_ids[0]),
                    (timestamp, "processing_operation", tied_processing_ids[1]),
                    (timestamp, "xlsx_csv_transformation", transformation_id),
                ],
                key=lambda entry: (entry[0], entry[1], entry[2].int),
                reverse=True,
            )
            assert [(item["source_type"], UUID(item["source_id"])) for item in all_items] == [
                (source_type, source_id) for _, source_type, source_id in expected_order
            ]

            by_source_id = {item["source_id"]: item for item in all_items}
            registration_item = by_source_id[str(registration_id)]
            assert registration_item["status"] == FileRegistrationStatus.NEEDS_ATTENTION.value
            assert registration_item["attempt_count"] == 2
            assert registration_item["last_error_code"] == "SAFE_REGISTRATION_CODE"
            assert registration_item["created_at"] == timestamp.isoformat().replace("+00:00", "Z")
            assert registration_item["updated_at"] == (
                (timestamp + timedelta(days=5)).isoformat().replace("+00:00", "Z")
            )
            assert registration_item["ingestion_batch_id"] is None
            assert registration_item["operation_type"] is None
            assert "must not be returned" not in str(all_items)

            transformation_item = by_source_id[str(transformation_id)]
            assert transformation_item["status"] == ProcessingOperationStatus.COMPLETED.value
            assert transformation_item["attempt_count"] == 3
            assert transformation_item["operation_type"] == (
                ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value
            )
            assert transformation_item["processing_operation_id"] == str(
                transformation_processing_id
            )
            assert transformation_item["processing_created_at"] == (
                (timestamp - timedelta(days=2)).isoformat().replace("+00:00", "Z")
            )
            assert transformation_item["processing_updated_at"] == (
                (timestamp + timedelta(days=7)).isoformat().replace("+00:00", "Z")
            )
            assert transformation_item["created_at"] == timestamp.isoformat().replace("+00:00", "Z")
            assert transformation_item["updated_at"] == (
                (timestamp + timedelta(days=3)).isoformat().replace("+00:00", "Z")
            )
            assert transformation_item["worksheet_id"] == str(worksheet_id)
            assert transformation_item["output_file_asset_id"] is None

            expected_item_fields = {
                "source_type",
                "source_id",
                "file_asset_id",
                "status",
                "created_at",
                "updated_at",
                "attempt_count",
                "last_error_code",
                "operation_type",
                "ingestion_batch_id",
                "processing_operation_id",
                "processing_created_at",
                "processing_updated_at",
                "worksheet_id",
                "output_file_asset_id",
            }
            assert all(set(item) == expected_item_fields for item in all_items)

            outsider_response = await client.get(
                f"/files/{file_asset_id}/activity",
                headers=outsider_headers,
            )
            missing_response = await client.get(
                f"/files/{uuid4()}/activity",
                headers=owner_headers,
            )
            assert outsider_response.status_code == missing_response.status_code == 404
            outsider_error = outsider_response.json()["error"]
            missing_error = missing_response.json()["error"]
            assert outsider_error["code"] == missing_error["code"]
            assert outsider_error["message"] == missing_error["message"]
            assert outsider_error["details"] == missing_error["details"]

            assert (
                await client.get(
                    f"/files/{file_asset_id}/activity?cursor=not-a-valid-cursor",
                    headers=owner_headers,
                )
            ).status_code == 422
            assert (
                await client.get(
                    f"/files/{file_asset_id}/activity?limit=101",
                    headers=owner_headers,
                )
            ).status_code == 422

        assert activity_query_count == 4
    finally:
        event.remove(event_target, "before_cursor_execute", count_activity_query)
        app.dependency_overrides.pop(get_auth_db_session, None)
```

## Test coverage represented in this file

- Workspace viewer read access and owner access, plus outsider and nonexistent-file responses with matching safe 404 envelopes.
- Empty feed response with no next cursor.
- Registration, non-transformation processing, and transformation aggregation; transformation appears once, not as both a transformation and processing row.
- Source-owned timestamps and transformation-linked processing lifecycle values; raw error text is not returned and the response has the exact common item fields.
- Deterministic newest-first traversal with exact timestamp ties across source types and processing UUIDs, using multiple cursor pages and asserting each source ID appears once.
- Invalid cursor and out-of-range limit validation.
- Activity-query counter: four union-query executions over the test’s four feed requests (one empty feed plus three pages for the populated feed). This verifies one set-based union query per request, not one query for the entire multi-page traversal; authorization queries do not contain `UNION ALL` and are not counted.