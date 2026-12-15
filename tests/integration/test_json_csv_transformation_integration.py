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


@pytest.mark.parametrize(
    ("source_bytes", "expected_status", "expected_csv", "expected_error_code"),
    [
        (
            b'[{"name":"Ada","score":17}]',
            ProcessingOperationStatus.COMPLETED,
            b"name,score\nAda,17\n",
            None,
        ),
        (
            b"{invalid json",
            ProcessingOperationStatus.FAILED,
            None,
            "JSON_CSV_MALFORMED",
        ),
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_json_csv_transformation_database_execution_and_failure(
    tmp_path: Path,
    source_bytes: bytes,
    expected_status: ProcessingOperationStatus,
    expected_csv: bytes | None,
    expected_error_code: str | None,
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
    source_key = str(uuid4())
    staged_source = tmp_path / "source.json"
    staged_source.write_bytes(source_bytes)
    await storage.store(staged_source, source_key)

    owner = User(email=f"json-csv-owner-{uuid4()}@example.test", password_hash="unused")
    workspace = Workspace(name=f"JSON CSV workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"JSON CSV project {uuid4()}")
    source_asset = FileAsset(
        project=project,
        original_filename="records.json",
        original_extension=".json",
        declared_media_type="application/json",
        size_bytes=len(source_bytes),
        sha256=hashlib.sha256(source_bytes).hexdigest(),
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    transformation_id: UUID | None = None
    output_asset_id: UUID | None = None
    owner_id: UUID | None = None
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
                    workspace,
                    project,
                    source_asset,
                    WorkspaceMembership(
                        workspace=workspace,
                        user=owner,
                        role=WorkspaceRole.OWNER,
                    ),
                ]
            )
            await session.flush()
            owner_id = owner.id
            workspace_id = workspace.id
            project_id = project.id
            source_asset_id = source_asset.id

        assert owner_id is not None
        assert workspace_id is not None
        assert project_id is not None
        assert source_asset_id is not None
        owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id, settings)}"}
        options = {"encoding": "utf-8-sig", "delimiter": ",", "include_header": True}

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            capabilities = await client.get(
                f"/projects/{project_id}/transformation-capabilities?source_format=json",
                headers=owner_headers,
            )
            assert capabilities.status_code == 200
            assert [item["identifier"] for item in capabilities.json()["items"]] == [
                "json-to-csv",
                "json-to-xlsx",
                "json-to-html",
            ]

            admitted = await client.post(
                f"/files/{source_asset_id}/json-csv-transformations",
                json=options,
                headers={"Idempotency-Key": "json-csv-integration", **owner_headers},
            )
            assert admitted.status_code == 202
            admission_body = admitted.json()
            transformation_id = UUID(admission_body["id"])
            operation_id = UUID(admission_body["processing_operation_id"])
            assert admission_body["transformation_identifier"] == "json-to-csv"
            assert admission_body["processing_operation_status"] == "pending"

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"json-csv-integration-worker-{uuid4()}",
            )
            execution = await worker.run_once()
            assert execution is not None
            expected_outcome = (
                ProcessingExecutionOutcome.COMPLETED
                if expected_status == ProcessingOperationStatus.COMPLETED
                else ProcessingExecutionOutcome.FAILED
            )
            assert execution.outcome == expected_outcome

            status_response = await client.get(
                f"/files/{source_asset_id}/json-csv-transformations/{transformation_id}",
                headers=owner_headers,
            )
            assert status_response.status_code == 200
            status_body = status_response.json()
            assert status_body["processing_operation_last_error_code"] == expected_error_code
            assert status_body["processing_operation_status"] == expected_status.value
            if expected_csv is not None:
                output_asset_id = UUID(status_body["output_file_asset_id"])
                downloaded = await client.get(
                    f"/files/{source_asset_id}/json-csv-transformations/{transformation_id}/content",
                    headers=owner_headers,
                )
                assert downloaded.status_code == 200
                assert downloaded.content == expected_csv
                assert downloaded.headers["content-type"].startswith("text/csv")
                assert "attachment" in downloaded.headers["content-disposition"]
            else:
                assert status_body["output_file_asset_id"] is None

        async with session_factory() as session:
            transformation = await session.get(XlsxCsvTransformation, transformation_id)
            operation = await session.get(ProcessingOperation, operation_id)
            source_after = await session.get(FileAsset, source_asset_id)
            assert transformation is not None
            assert transformation.worksheet_id is None
            assert transformation.transformation_identifier == "json-to-csv"
            assert transformation.transformation_options == options
            assert operation is not None
            assert operation.status == expected_status
            assert source_after is not None
            assert source_after.size_bytes == len(source_bytes)
            assert source_after.sha256 == hashlib.sha256(source_bytes).hexdigest()
            if expected_csv is not None:
                output_asset = await session.get(FileAsset, output_asset_id)
                intent = await session.scalar(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id == transformation_id
                    )
                )
                assert output_asset is not None
                assert output_asset.project_id == project_id
                assert output_asset.original_filename == "records.csv"
                assert output_asset.original_extension == ".csv"
                assert output_asset.declared_media_type == "text/csv"
                assert output_asset.size_bytes == len(expected_csv)
                assert output_asset.sha256 == hashlib.sha256(expected_csv).hexdigest()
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
            if owner_id is not None:
                await session.execute(delete(User).where(User.id == owner_id))
        await engine.dispose()
