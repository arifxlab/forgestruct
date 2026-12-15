import hashlib
from collections.abc import AsyncGenerator
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
import pytest_asyncio
from backend.app.core.auth import (
    create_access_token,
    get_auth_db_session,
    hash_password,
)
from backend.app.core.config import Settings, get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.project_inventory import ProjectInventory
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.project_inventory_admission import admit_project_inventory
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


@pytest_asyncio.fixture
async def isolated_inventory_session() -> AsyncGenerator[AsyncSession, None]:
    settings = get_settings()
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
    )
    schema_name = f"test_inventory_{uuid4().hex}"
    try:
        async with engine.connect() as connection:
            outer_transaction = await connection.begin()
            await connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
            await connection.execute(text(f'SET LOCAL search_path TO "{schema_name}"'))
            tables = [
                Base.metadata.tables[table_name]
                for table_name in (
                    "workspaces",
                    "projects",
                    "users",
                    "workspace_memberships",
                    "ingestion_batches",
                    "file_registration_operations",
                    "processing_operations",
                    "file_assets",
                    "project_inventories",
                )
            ]
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(
                    sync_connection,
                    tables=tables,
                )
            )
            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await outer_transaction.rollback()
    finally:
        await engine.dispose()


def create_worker_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


def build_project_zip() -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("README.md", b"Project inventory integration test")
        archive.writestr("src/main.py", b"print('not executed')\n")
    return output.getvalue()


@pytest.mark.asyncio
async def test_project_inventory_worker_persistence_and_authorized_api(
    isolated_inventory_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings: Settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    content = build_project_zip()
    storage_key = str(uuid4())
    staged_archive = tmp_path / "uploaded.zip"
    staged_archive.write_bytes(content)
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    await storage.store(staged_archive, storage_key)

    workspace = Workspace(name=f"Project Inventory Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Project Inventory Project {uuid4()}")
    file_asset = FileAsset(
        project=project,
        original_filename="source.zip",
        original_extension=".zip",
        declared_media_type="application/zip",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    isolated_inventory_session.add(file_asset)
    await isolated_inventory_session.flush()
    file_asset_id = file_asset.id
    workspace_id = workspace.id
    session_factory = create_worker_session_factory(isolated_inventory_session)

    async with session_factory() as session:
        operation = await admit_project_inventory(session, file_asset_id, settings)
        operation_id = operation.id
    async with session_factory() as session:
        replay = await admit_project_inventory(session, file_asset_id, settings)
        assert replay.id == operation_id

    worker = ProcessingOperationWorker(session_factory, settings, "project-inventory-worker")
    execution = await worker.run_once()
    assert execution is not None
    assert execution.operation_id == operation_id
    assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        inventory = await session.scalar(
            select(ProjectInventory).where(ProjectInventory.file_asset_id == file_asset_id)
        )
        assert operation is not None
        assert operation.operation_type == ProcessingOperationType.PROJECT_INVENTORY
        assert operation.status == ProcessingOperationStatus.COMPLETED
        assert inventory is not None
        assert inventory.processing_operation_id == operation_id
        assert inventory.source_sha256 == hashlib.sha256(content).hexdigest()
        assert inventory.source_format == "zip"
        assert inventory.file_count == 2
        assert [(entry["path"], entry["file_type"]) for entry in inventory.entries] == [
            ("README.md", "markdown"),
            ("src/main.py", "python"),
        ]

    stored = await storage.inspect(storage_key)
    assert stored.size_bytes == len(content)
    assert stored.sha256 == hashlib.sha256(content).hexdigest()

    owner_id = uuid4()
    viewer_id = uuid4()
    outsider_id = uuid4()
    isolated_inventory_session.add_all(
        [
            User(
                id=owner_id,
                email=f"inventory-owner-{owner_id}@example.test",
                password_hash=hash_password("project inventory integration password"),
            ),
            User(
                id=viewer_id,
                email=f"inventory-viewer-{viewer_id}@example.test",
                password_hash=hash_password("project inventory integration password"),
            ),
            User(
                id=outsider_id,
                email=f"inventory-outsider-{outsider_id}@example.test",
                password_hash=hash_password("project inventory integration password"),
            ),
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=owner_id,
                role=WorkspaceRole.OWNER,
            ),
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
            ),
        ]
    )
    await isolated_inventory_session.flush()

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            try:
                yield session
            finally:
                if session.in_transaction():
                    await session.commit()

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    app.dependency_overrides[get_db_session] = override_db_session
    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id, settings)}"}
    viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id, settings)}"}
    outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id, settings)}"}
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            accepted = await client.post(
                f"/files/{file_asset_id}/project-inventory",
                headers=owner_headers,
            )
            result = await client.get(
                f"/processing-operations/{operation_id}/project-inventory",
                headers=owner_headers,
            )
            viewer_write = await client.post(
                f"/files/{file_asset_id}/project-inventory",
                headers=viewer_headers,
            )
            outsider_result = await client.get(
                f"/processing-operations/{operation_id}/project-inventory",
                headers=outsider_headers,
            )

        assert accepted.status_code == 202
        assert UUID(accepted.json()["id"]) == operation_id
        assert result.status_code == 200
        assert result.json()["inventory_sha256"] == inventory.inventory_sha256
        assert [entry["path"] for entry in result.json()["entries"]] == [
            "README.md",
            "src/main.py",
        ]
        assert viewer_write.status_code == 403
        assert outsider_result.status_code == 404
    finally:
        app.dependency_overrides.pop(get_auth_db_session, None)
        app.dependency_overrides.pop(get_db_session, None)
