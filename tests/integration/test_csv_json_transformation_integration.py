import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import create_access_token, get_auth_db_session
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


@pytest.mark.asyncio(loop_scope="module")
async def test_csv_json_transformation_database_execution_and_authorization(
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    engine = create_async_engine(settings.database_url.get_secret_value(), poolclass=NullPool)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    source_bytes = b"name,amount\r\nAda,17\r\n"
    source_key = str(uuid4())
    staged_source = tmp_path / "source.csv"
    staged_source.write_bytes(source_bytes)
    await storage.store(staged_source, source_key)

    owner = User(email=f"csv-json-owner-{uuid4()}@example.test", password_hash="unused")
    viewer = User(email=f"csv-json-viewer-{uuid4()}@example.test", password_hash="unused")
    outsider = User(email=f"csv-json-outsider-{uuid4()}@example.test", password_hash="unused")
    workspace = Workspace(name=f"CSV JSON workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"CSV JSON project {uuid4()}")
    source_asset = FileAsset(
        project=project,
        original_filename="records.csv",
        original_extension=".csv",
        declared_media_type="text/csv",
        size_bytes=len(source_bytes),
        sha256=hashlib.sha256(source_bytes).hexdigest(),
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    transformation_id: UUID | None = None
    output_asset_id: UUID | None = None
    owner_id: UUID | None = None
    viewer_id: UUID | None = None
    outsider_id: UUID | None = None
    workspace_id: UUID | None = None
    project_id: UUID | None = None
    source_asset_id: UUID | None = None
    dependency_overrides = {
        get_db_session: app.dependency_overrides.get(get_db_session),
        get_auth_db_session: app.dependency_overrides.get(get_auth_db_session),
        get_settings: app.dependency_overrides.get(get_settings),
    }

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_auth_db_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        async with session_factory() as session, session.begin():
            session.add_all(
                [
                    owner,
                    viewer,
                    outsider,
                    workspace,
                    project,
                    source_asset,
                    WorkspaceMembership(
                        workspace=workspace,
                        user=owner,
                        role=WorkspaceRole.OWNER,
                    ),
                    WorkspaceMembership(
                        workspace=workspace,
                        user=viewer,
                        role=WorkspaceRole.VIEWER,
                    ),
                ]
            )
            await session.flush()
            owner_id = owner.id
            viewer_id = viewer.id
            outsider_id = outsider.id
            workspace_id = workspace.id
            project_id = project.id
            source_asset_id = source_asset.id

        assert owner_id is not None
        assert viewer_id is not None
        assert outsider_id is not None
        assert workspace_id is not None
        assert project_id is not None
        assert source_asset_id is not None

        owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id, settings)}"}
        viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id, settings)}"}
        outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id, settings)}"}
        request_options = {
            "encoding": "utf-8-sig",
            "delimiter": ",",
            "has_header": True,
        }
        expected_json = b'[{"name":"Ada","amount":"17"}]\n'

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            unauthorized = await client.get(f"/projects/{project_id}/transformation-capabilities")
            assert unauthorized.status_code == 401

            hidden = await client.get(
                f"/projects/{project_id}/transformation-capabilities",
                headers=outsider_headers,
            )
            assert hidden.status_code == 404

            capabilities = await client.get(
                f"/projects/{project_id}/transformation-capabilities",
                headers=owner_headers,
            )
            assert capabilities.status_code == 200
            items = {item["identifier"]: item for item in capabilities.json()["items"]}
            assert items["csv-to-json"]["source_format"] == "csv"
            assert items["csv-to-json"]["target_format"] == "json"
            assert items["xlsx-to-csv"]["source_format"] == "xlsx"
            assert items["xlsx-to-csv"]["target_format"] == "csv"

            viewer_admission = await client.post(
                f"/files/{source_asset_id}/csv-json-transformations",
                json=request_options,
                headers={"Idempotency-Key": "viewer-denied", **viewer_headers},
            )
            assert viewer_admission.status_code == 403

            admitted = await client.post(
                f"/files/{source_asset_id}/csv-json-transformations",
                json=request_options,
                headers={"Idempotency-Key": "csv-json-integration", **owner_headers},
            )
            assert admitted.status_code == 202
            admission_body = admitted.json()
            transformation_id = UUID(admission_body["id"])
            operation_id = UUID(admission_body["processing_operation_id"])
            assert admission_body["transformation_identifier"] == "csv-to-json"
            assert admission_body["processing_operation_status"] == "pending"

            pending_status = await client.get(
                f"/files/{source_asset_id}/csv-json-transformations/{transformation_id}",
                headers=owner_headers,
            )
            assert pending_status.status_code == 200
            assert pending_status.json()["processing_operation_status"] == "pending"

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"csv-json-integration-worker-{uuid4()}",
            )
            execution = await worker.run_once()
            assert execution is not None
            assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

            completed_status = await client.get(
                f"/files/{source_asset_id}/csv-json-transformations/{transformation_id}",
                headers=owner_headers,
            )
            assert completed_status.status_code == 200
            status_body = completed_status.json()
            assert status_body["processing_operation_status"] == "completed"
            assert status_body["transformation_identifier"] == "csv-to-json"
            assert status_body["output_file_asset"]["project_id"] == str(project_id)
            assert status_body["output_file_asset"]["original_extension"] == ".json"
            assert status_body["output_file_asset"]["declared_media_type"] == "application/json"
            output_asset_id = UUID(status_body["output_file_asset_id"])

            downloaded = await client.get(
                f"/files/{source_asset_id}/csv-json-transformations/{transformation_id}/content",
                headers=owner_headers,
            )
            assert downloaded.status_code == 200
            assert downloaded.content == expected_json
            assert downloaded.headers["content-type"].startswith("application/json")
            assert "attachment" in downloaded.headers["content-disposition"]

            hidden_status = await client.get(
                f"/files/{source_asset_id}/csv-json-transformations/{transformation_id}",
                headers=outsider_headers,
            )
            assert hidden_status.status_code == 404

        async with session_factory() as session:
            transformation = await session.get(XlsxCsvTransformation, transformation_id)
            operation = await session.get(ProcessingOperation, operation_id)
            output_asset = await session.get(FileAsset, output_asset_id)
            source_after = await session.get(FileAsset, source_asset_id)
            intent = await session.scalar(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.transformation_id == transformation_id
                )
            )
            assert transformation is not None
            assert transformation.worksheet_id is None
            assert transformation.transformation_options == request_options
            assert operation is not None
            assert operation.status == ProcessingOperationStatus.COMPLETED
            assert output_asset is not None
            assert output_asset.project_id == project_id
            assert output_asset.original_filename == "records.json"
            assert output_asset.size_bytes == len(expected_json)
            assert output_asset.sha256 == hashlib.sha256(expected_json).hexdigest()
            assert source_after is not None
            assert source_after.size_bytes == len(source_bytes)
            assert source_after.sha256 == hashlib.sha256(source_bytes).hexdigest()
            assert intent is not None
            assert intent.state == StorageWriteIntentState.PUBLISHED
            assert intent.object_key == str(transformation_id)

    finally:
        for dependency, override in dependency_overrides.items():
            if override is None:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = override

        async with session_factory() as session, session.begin():
            if transformation_id is not None:
                await session.execute(
                    delete(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id == transformation_id
                    )
                )
                await session.execute(
                    delete(XlsxCsvTransformation).where(
                        XlsxCsvTransformation.id == transformation_id
                    )
                )
            if source_asset_id is not None:
                await session.execute(
                    delete(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id == source_asset_id
                    )
                )
                asset_ids = [source_asset_id]
                if output_asset_id is not None:
                    asset_ids.append(output_asset_id)
                await session.execute(delete(FileAsset).where(FileAsset.id.in_(asset_ids)))
            if project_id is not None:
                await session.execute(delete(Project).where(Project.id == project_id))
            if workspace_id is not None:
                await session.execute(
                    delete(WorkspaceMembership).where(
                        WorkspaceMembership.workspace_id == workspace_id
                    )
                )
                await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
            user_ids = [
                user_id for user_id in (owner_id, viewer_id, outsider_id) if user_id is not None
            ]
            if user_ids:
                await session.execute(delete(User).where(User.id.in_(user_ids)))
        await engine.dispose()
