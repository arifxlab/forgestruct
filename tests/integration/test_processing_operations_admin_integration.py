import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core.auth import create_access_token
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.services.file_deletion import request_file_deletion
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_lease import (
    ProcessingLeaseLostError,
    renew_processing_lease,
)
from backend.app.services.processing_operations_admin import (
    OperationNotEligibleError,
    recover_processing_operation,
    retry_failed_processing_operation,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_processing_fixture(
    *,
    status: ProcessingOperationStatus = ProcessingOperationStatus.PROCESSING,
    attempt_count: int = 1,
    operation_type: ProcessingOperationType = ProcessingOperationType.PDF_EXTRACTION,
) -> tuple[UUID, UUID, UUID, UUID]:
    workspace = Workspace(name=f"Operations Admin Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Operations Admin Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="operation-admin.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"operations-admin/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=operation_type,
        status=status,
        attempt_count=attempt_count,
        lease_generation=3 if status == ProcessingOperationStatus.PROCESSING else 0,
        lease_owner="admin-integration-worker"
        if status == ProcessingOperationStatus.PROCESSING
        else None,
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=5)
        if status == ProcessingOperationStatus.PROCESSING
        else None,
    )
    async with AsyncSessionFactory() as session:
        session.add(operation)
        await session.flush()
        ids = workspace.id, project.id, asset.id, operation.id
        await session.commit()
    return ids


async def cleanup_processing_fixture(
    ids: tuple[UUID, UUID, UUID, UUID],
) -> None:
    workspace_id, project_id, asset_id, operation_id = ids
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            delete(StorageWriteIntent).where(StorageWriteIntent.file_asset_id == asset_id)
        )
        await session.execute(
            delete(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )
        await session.execute(delete(FileAsset).where(FileAsset.id == asset_id))
        await session.execute(delete(Project).where(Project.id == project_id))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest.mark.asyncio(loop_scope="module")
async def test_recovery_fences_stale_worker_and_is_idempotent() -> None:
    ids = await create_processing_fixture()
    operation_id, asset_id = ids[3], ids[2]
    settings = get_settings().model_copy(
        update={
            "processing_worker_max_attempts": 3,
            "processing_retry_initial_delay_seconds": 10,
            "processing_retry_backoff_multiplier": 2.0,
            "processing_retry_jitter_ratio": 0.0,
        }
    )
    stale_claim = ProcessingClaim(
        operation_id=operation_id,
        file_asset_id=asset_id,
        operation_type=ProcessingOperationType.PDF_EXTRACTION.value,
        attempt_count=1,
        lease_generation=3,
        lease_owner="admin-integration-worker",
        # The old worker's local snapshot is still live while PostgreSQL says its lease expired.
        lease_expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    try:
        async with AsyncSessionFactory() as session:
            result = await recover_processing_operation(
                session,
                operation_id,
                actor_user_id=uuid4(),
                reason="checked by an operator",
                settings=settings,
            )
        assert result.status == ProcessingOperationStatus.RETRY_WAIT
        assert result.lease_generation == 4
        assert result.next_attempt_at is not None

        async with AsyncSessionFactory() as session, session.begin():
            recovered = await session.get(ProcessingOperation, operation_id)
            assert recovered is not None
            recovered.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        async with AsyncSessionFactory() as session:
            new_claim = await claim_next_processing_operation(
                session,
                worker_id="recovery-next-worker",
                lease_seconds=60,
                settings=settings,
            )
        assert new_claim is not None
        assert new_claim.lease_generation == 5

        async with AsyncSessionFactory() as session:
            with pytest.raises(ProcessingLeaseLostError):
                await renew_processing_lease(session, stale_claim, lease_seconds=60)
        async with AsyncSessionFactory() as session:
            with pytest.raises(OperationNotEligibleError):
                await recover_processing_operation(
                    session,
                    operation_id,
                    actor_user_id=uuid4(),
                    reason="checked by an operator",
                    settings=settings,
                )
        async with AsyncSessionFactory() as session:
            stored = await session.get(ProcessingOperation, operation_id)
            assert stored is not None
            assert stored.status == ProcessingOperationStatus.PROCESSING
            assert stored.lease_owner == "recovery-next-worker"
            assert stored.lease_generation == 5
            assert stored.recovery_count == 1
            assert stored.last_recovered_at is not None
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_recovery_schedules_exactly_one_retry() -> None:
    ids = await create_processing_fixture()
    operation_id = ids[3]
    settings = get_settings().model_copy(update={"processing_worker_max_attempts": 3})

    async def recover_once() -> str:
        async with AsyncSessionFactory() as session:
            try:
                await recover_processing_operation(
                    session,
                    operation_id,
                    actor_user_id=uuid4(),
                    reason="checked by an operator",
                    settings=settings,
                )
                return "recovered"
            except OperationNotEligibleError:
                return "skipped"

    try:
        outcomes = await asyncio.gather(recover_once(), recover_once())
        assert sorted(outcomes) == ["recovered", "skipped"]
        async with AsyncSessionFactory() as session:
            stored = await session.get(ProcessingOperation, operation_id)
            assert stored is not None
            assert stored.recovery_count == 1
            assert stored.lease_generation == 4
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_expired_operation_at_attempt_limit_moves_to_attention() -> None:
    ids = await create_processing_fixture(attempt_count=2)
    operation_id = ids[3]
    settings = get_settings().model_copy(update={"processing_worker_max_attempts": 2})
    try:
        async with AsyncSessionFactory() as session:
            result = await recover_processing_operation(
                session,
                operation_id,
                actor_user_id=uuid4(),
                reason="checked by an operator",
                settings=settings,
            )
        assert result.status == ProcessingOperationStatus.NEEDS_ATTENTION
        async with AsyncSessionFactory() as session:
            stored = await session.get(ProcessingOperation, operation_id)
            assert stored is not None
            assert stored.next_attempt_at is None
            assert stored.last_error_code == "PROCESSING_ATTEMPTS_EXHAUSTED"
    finally:
        await cleanup_processing_fixture(ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_failed_retry_respects_attempt_limit_and_backoff() -> None:
    eligible_ids = await create_processing_fixture(
        status=ProcessingOperationStatus.FAILED,
        attempt_count=1,
    )
    exhausted_ids = await create_processing_fixture(
        status=ProcessingOperationStatus.FAILED,
        attempt_count=2,
    )
    settings = get_settings().model_copy(
        update={
            "processing_worker_max_attempts": 2,
            "processing_retry_initial_delay_seconds": 10,
            "processing_retry_jitter_ratio": 0.0,
        }
    )
    try:
        async with AsyncSessionFactory() as session:
            result = await retry_failed_processing_operation(
                session,
                eligible_ids[3],
                actor_user_id=uuid4(),
                reason="checked by an operator",
                settings=settings,
            )
        assert result.status == ProcessingOperationStatus.RETRY_WAIT
        assert result.next_attempt_at is not None
        async with AsyncSessionFactory() as session:
            with pytest.raises(OperationNotEligibleError):
                await retry_failed_processing_operation(
                    session,
                    exhausted_ids[3],
                    actor_user_id=uuid4(),
                    reason="checked by an operator",
                    settings=settings,
                )
    finally:
        await cleanup_processing_fixture(eligible_ids)
        await cleanup_processing_fixture(exhausted_ids)


@pytest.mark.asyncio(loop_scope="module")
async def test_recovering_purge_keeps_the_file_tombstone() -> None:
    storage_key = f"operations-purge/{uuid4()}.pdf"
    workspace = Workspace(name=f"Operations Purge Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Operations Purge Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="purge-admin.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="b" * 64,
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=asset.storage_key,
        file_asset=asset,
        state=StorageWriteIntentState.PUBLISHED,
    )
    async with AsyncSessionFactory() as session:
        session.add_all([asset, intent])
        await session.flush()
        ids = workspace.id, project.id, asset.id
        await session.commit()
    operation_id: UUID | None = None
    try:
        async with AsyncSessionFactory() as session:
            purge = await request_file_deletion(session, ids[2], actor_user_id=uuid4())
            operation_id = purge.id
            purge.status = ProcessingOperationStatus.PROCESSING
            purge.attempt_count = 1
            purge.lease_generation = 1
            purge.lease_owner = "purge-admin-worker"
            purge.lease_expires_at = datetime.now(UTC) - timedelta(minutes=5)
            await session.commit()
        async with AsyncSessionFactory() as session:
            result = await recover_processing_operation(
                session, operation_id, actor_user_id=uuid4(), reason="checked by an operator"
            )
            assert result.status == ProcessingOperationStatus.RETRY_WAIT
        async with AsyncSessionFactory() as session:
            retained_asset = await session.get(FileAsset, ids[2])
            assert retained_asset is not None
            assert retained_asset.status == FileAssetStatus.DELETED
            assert retained_asset.deletion_operation_id == operation_id
            assert retained_asset.storage_key is None
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(StorageWriteIntent).where(StorageWriteIntent.file_asset_id == ids[2])
            )
            if operation_id is not None:
                await session.execute(
                    update(FileAsset)
                    .where(FileAsset.id == ids[2])
                    .values(
                        status=FileAssetStatus.AVAILABLE,
                        deletion_operation_id=None,
                        deleted_at=None,
                        original_filename="purge-admin.pdf",
                        original_extension=".pdf",
                        declared_media_type="application/pdf",
                        size_bytes=1,
                        sha256="b" * 64,
                        storage_backend="local",
                        storage_key=storage_key,
                    )
                )
                await session.execute(
                    delete(ProcessingOperation).where(ProcessingOperation.id == operation_id)
                )
            await session.execute(delete(FileAsset).where(FileAsset.id == ids[2]))
            await session.execute(delete(Project).where(Project.id == ids[1]))
            await session.execute(delete(Workspace).where(Workspace.id == ids[0]))


@pytest.mark.asyncio(loop_scope="module")
async def test_operator_api_authorization_filters_and_pagination() -> None:
    operator = User(
        email=f"operations-operator-{uuid4()}@example.test",
        password_hash="unused-in-integration-test",
        is_platform_operator=True,
    )
    regular_user = User(
        email=f"operations-user-{uuid4()}@example.test",
        password_hash="unused-in-integration-test",
    )
    workspace = Workspace(name=f"Operations API Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Operations API Project {uuid4()}")
    failed_asset = FileAsset(
        project=project,
        original_filename="failed.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="c" * 64,
        storage_key=f"operations-api/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    pending_asset = FileAsset(
        project=project,
        original_filename="pending.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="d" * 64,
        storage_key=f"operations-api/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    attention_asset = FileAsset(
        project=project,
        original_filename="attention.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="e" * 64,
        storage_key=f"operations-api/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    failed = ProcessingOperation(
        file_asset=failed_asset,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=ProcessingOperationStatus.FAILED,
        attempt_count=1,
        last_error_code="SAFE_TEST_ERROR",
        last_error="A safe test diagnostic.",
    )
    pending = ProcessingOperation(
        file_asset=pending_asset,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
    )
    attention = ProcessingOperation(
        file_asset=attention_asset,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=ProcessingOperationStatus.NEEDS_ATTENTION,
        attempt_count=8,
        lease_generation=5,
        recovery_count=2,
        last_error_code="PROCESSING_ATTEMPTS_EXHAUSTED",
        last_error="A safe intervention-required diagnostic.",
    )
    project_owned = ProcessingOperation(
        project=project,
        operation_type=ProcessingOperationType.PROJECT_PURGE,
        status=ProcessingOperationStatus.FAILED,
        attempt_count=2,
        last_error_code="PROJECT_PURGE_FAILED",
        last_error="A project-owned operation failure.",
    )
    async with AsyncSessionFactory() as session:
        session.add_all([operator, regular_user, failed, pending, attention, project_owned])
        await session.flush()
        operator_id, regular_user_id = operator.id, regular_user.id
        workspace_id = workspace.id
        failed_id, pending_id = failed.id, pending.id
        attention_id = attention.id
        project_owned_id = project_owned.id
        await session.commit()

    settings = get_settings()
    operator_token = create_access_token(operator_id, settings)
    regular_token = create_access_token(regular_user_id, settings)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            denied = await client.get("/platform/processing-operations")
            assert denied.status_code == 401
            denied = await client.get(
                "/platform/processing-operations",
                headers={"Authorization": f"Bearer {regular_token}"},
            )
            assert denied.status_code == 403
            dashboard_unauthenticated = await client.get(
                "/platform/processing-operations/dashboard"
            )
            dashboard_denied = await client.get(
                "/platform/processing-operations/dashboard",
                headers={"Authorization": f"Bearer {regular_token}"},
            )
            assert dashboard_unauthenticated.status_code == 401
            assert dashboard_denied.status_code == 403
            dashboard_response = await client.get(
                "/platform/processing-operations/dashboard",
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert dashboard_response.status_code == 200
            dashboard_body = dashboard_response.json()
            assert "due_retry_count" in dashboard_body
            assert "oldest_due_retry_age_seconds" in dashboard_body
            assert dashboard_body["workers"]["active_worker_count"] >= 0
            assert dashboard_body["workers"]["stale_worker_count"] >= 0
            assert any(
                item["id"] == str(attention_id) for item in dashboard_body["recent_failures"]
            )
            project_failure = next(
                item
                for item in dashboard_body["recent_failures"]
                if item["id"] == str(project_owned_id)
            )
            assert project_failure["file_asset_id"] is None
            assert project_failure["project_id"] == str(project.id)

            attention_retry = await client.post(
                f"/platform/processing-operations/{attention_id}/retry",
                json={"reason": "checked by an operator"},
                headers={"Authorization": f"Bearer {regular_token}"},
            )
            assert attention_retry.status_code == 403
            attention_retry = await client.post(
                f"/platform/processing-operations/{attention_id}/retry",
                json={"reason": "checked by an operator"},
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert attention_retry.status_code == 409
            attention_details = await client.get(
                f"/platform/processing-operations/{attention_id}",
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert attention_details.status_code == 200
            assert attention_details.json()["status"] == "needs_attention"
            assert attention_details.json()["attempt_count"] == 8
            assert attention_details.json()["lease_generation"] == 5
            assert attention_details.json()["recovery_count"] == 2
            project_details_denied = await client.get(
                f"/platform/processing-operations/{project_owned_id}",
                headers={"Authorization": f"Bearer {regular_token}"},
            )
            assert project_details_denied.status_code == 403
            project_details = await client.get(
                f"/platform/processing-operations/{project_owned_id}",
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert project_details.status_code == 200
            assert project_details.json()["file_asset_id"] is None
            assert project_details.json()["project_id"] == str(project.id)
            assert project_details.json()["workspace_id"] == str(workspace_id)
            assert project_details.json()["operation_type"] == "project_purge"

            metrics_unauthenticated = await client.get("/health/metrics")
            metrics_denied = await client.get(
                "/health/metrics",
                headers={"Authorization": f"Bearer {regular_token}"},
            )
            metrics_response = await client.get(
                "/health/metrics",
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert metrics_unauthenticated.status_code == 401
            assert metrics_denied.status_code == 403
            assert metrics_response.status_code == 200
            assert "worker_processes" in metrics_response.json()

            filtered = await client.get(
                "/platform/processing-operations",
                params={
                    "status": "failed",
                    "operation_type": "pdf_extraction",
                    "workspace_id": str(workspace_id),
                    "limit": 1,
                },
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert filtered.status_code == 200
            filtered_body = filtered.json()
            assert filtered_body["total"] == 1
            assert [item["id"] for item in filtered_body["items"]] == [str(failed_id)]

            unfiltered = await client.get(
                "/platform/processing-operations",
                params={"workspace_id": str(workspace_id), "limit": 10},
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert unfiltered.status_code == 200
            unfiltered_body = unfiltered.json()
            expected_operation_ids = {
                str(failed_id),
                str(pending_id),
                str(attention_id),
                str(project_owned_id),
            }
            assert unfiltered_body["total"] == len(expected_operation_ids)
            assert {item["id"] for item in unfiltered_body["items"]} == expected_operation_ids
            assert all(item["project_id"] == str(project.id) for item in unfiltered_body["items"])
            assert all(
                item["workspace_id"] == str(workspace_id) for item in unfiltered_body["items"]
            )
            project_owned_items = [
                item for item in unfiltered_body["items"] if item["id"] == str(project_owned_id)
            ]
            assert len(project_owned_items) == 1
            assert project_owned_items[0]["file_asset_id"] is None

            project_type_filter = await client.get(
                "/platform/processing-operations",
                params={
                    "operation_type": "project_purge",
                    "workspace_id": str(workspace_id),
                },
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert project_type_filter.status_code == 200
            assert project_type_filter.json()["total"] == 1
            assert [item["id"] for item in project_type_filter.json()["items"]] == [
                str(project_owned_id)
            ]

            project_filter = await client.get(
                "/platform/processing-operations",
                params={"project_id": str(project.id), "limit": 10},
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert project_filter.status_code == 200
            assert project_filter.json()["total"] == len(expected_operation_ids)
            assert {item["id"] for item in project_filter.json()["items"]} == expected_operation_ids

            first_page = await client.get(
                "/platform/processing-operations",
                params={"workspace_id": str(workspace_id), "limit": 2, "offset": 0},
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            second_page = await client.get(
                "/platform/processing-operations",
                params={"workspace_id": str(workspace_id), "limit": 2, "offset": 2},
                headers={"Authorization": f"Bearer {operator_token}"},
            )
            assert first_page.status_code == second_page.status_code == 200
            assert first_page.json()["total"] == second_page.json()["total"] == 4
            paginated_ids = [
                item["id"]
                for page in (first_page.json(), second_page.json())
                for item in page["items"]
            ]
            assert len(paginated_ids) == len(set(paginated_ids)) == 4
            assert set(paginated_ids) == expected_operation_ids
    finally:
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                delete(ProcessingOperation).where(
                    ProcessingOperation.id.in_(
                        [failed_id, pending_id, attention_id, project_owned_id]
                    )
                )
            )
            await session.execute(
                delete(FileAsset).where(
                    FileAsset.id.in_([failed_asset.id, pending_asset.id, attention_asset.id])
                )
            )
            await session.execute(delete(Project).where(Project.id == project.id))
            await session.execute(delete(Workspace).where(Workspace.id == workspace.id))
            await session.execute(delete(User).where(User.id.in_([operator_id, regular_user_id])))


@pytest.mark.asyncio(loop_scope="module")
async def test_ownerless_processing_operation_is_rejected_by_database_constraint() -> None:
    operation_id = uuid4()
    operation = ProcessingOperation(
        id=operation_id,
        operation_type=ProcessingOperationType.PROJECT_PURGE,
    )
    async with AsyncSessionFactory() as session:
        session.add(operation)
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
        assert await session.get(ProcessingOperation, operation_id) is None
