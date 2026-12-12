import asyncio
import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration import register_staged_file
from backend.app.services.file_staging import StagedFile
from backend.app.storage.local import LocalStorageBackend
from backend.app.storage.types import StoredObjectMetadata
from sqlalchemy import event, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


class BlockingStorage:
    """In-memory storage fake with deterministic operation barriers."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.store_started = asyncio.Event()
        self.allow_store_completion = asyncio.Event()
        self.store_finished = asyncio.Event()
        self.delete_called = asyncio.Event()

    async def store(self, source: Path, storage_key: str) -> None:
        self.store_started.set()
        await self.allow_store_completion.wait()
        self.objects[storage_key] = source.read_bytes()
        self.store_finished.set()

    async def store_with_intent(
        self,
        source: Path,
        storage_key: str,
        *,
        before_write,
        after_write,
    ) -> StoredObjectMetadata:
        await before_write()
        operation = asyncio.create_task(self.store(source, storage_key))
        cancellation_requested = False
        while not operation.done():
            try:
                await asyncio.shield(operation)
            except asyncio.CancelledError:
                cancellation_requested = True
            except BaseException:
                break
        operation.result()
        await after_write()
        if cancellation_requested:
            raise asyncio.CancelledError
        content = self.objects[storage_key]
        return StoredObjectMetadata(
            storage_key=storage_key,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
        )

    async def delete(self, storage_key: str) -> None:
        self.delete_called.set()
        self.objects.pop(storage_key, None)

    async def exists(self, storage_key: str) -> bool:
        return storage_key in self.objects


async def create_project(session: AsyncSession) -> Project:
    """Create and persist a project for a registration test."""

    workspace = Workspace(name=f"Registration Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name="Registration Test Project",
    )

    session.add(project)
    await session.flush()
    await session.commit()

    return project


@pytest.mark.asyncio
async def test_register_staged_file_persists_database_and_storage(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    content = b"ForgeStruct integration registration test"
    staged_path = tmp_path / "staged-upload.pdf"
    staged_path.write_bytes(content)

    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )

    project = await create_project(db_session)
    storage = LocalStorageBackend(tmp_path / "persistent-storage")

    asset = await register_staged_file(
        db_session,
        storage,
        staged_file,
        project_id=project.id,
        original_filename="documents/report.pdf",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    assert asset.id is not None
    assert asset.project_id == project.id
    assert asset.original_filename == "report.pdf"
    assert asset.original_extension == ".pdf"
    assert asset.declared_media_type == "application/pdf"
    assert asset.size_bytes == len(content)
    assert asset.sha256 == hashlib.sha256(content).hexdigest()
    assert asset.status == FileAssetStatus.AVAILABLE

    persisted_asset = await db_session.scalar(select(FileAsset).where(FileAsset.id == asset.id))

    assert persisted_asset is not None
    assert persisted_asset.storage_key == asset.storage_key

    assert await storage.exists(asset.storage_key) is True

    stored_path = tmp_path / "persistent-storage" / asset.storage_key
    assert stored_path.read_bytes() == content

    assert staged_path.exists()


@pytest.mark.asyncio
async def test_register_staged_file_compensates_when_database_flush_fails(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    content = b"ForgeStruct compensation integration test"
    staged_path = tmp_path / "staged-upload.pdf"
    staged_path.write_bytes(content)

    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )

    project = await create_project(db_session)
    storage = LocalStorageBackend(tmp_path / "compensation-storage")

    def violate_storage_backend_limit(
        session: object,
        flush_context: object,
        instances: object,
    ) -> None:
        """Force PostgreSQL to reject the new asset's backend value."""

        for instance in db_session.new:
            if isinstance(instance, FileAsset):
                instance.storage_backend = "x" * 31

    event.listen(
        db_session.sync_session,
        "before_flush",
        violate_storage_backend_limit,
    )

    try:
        with pytest.raises(DBAPIError):
            await register_staged_file(
                db_session,
                storage,
                staged_file,
                project_id=project.id,
                original_filename="report.pdf",
                storage_backend="local",
            )
    finally:
        event.remove(
            db_session.sync_session,
            "before_flush",
            violate_storage_backend_limit,
        )

    storage_root = tmp_path / "compensation-storage"

    assert storage_root.exists()
    assert list(storage_root.iterdir()) == []


@pytest.mark.asyncio
async def test_register_staged_file_rolls_back_and_compensates_after_cancellation(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    content = b"ForgeStruct cancellation integration test"
    staged_path = tmp_path / "staged-upload.pdf"
    staged_path.write_bytes(content)
    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    project = await create_project(db_session)
    project_id = project.id
    storage = BlockingStorage()
    registration = asyncio.create_task(
        register_staged_file(
            db_session,
            storage,
            staged_file,
            project_id=project_id,
            original_filename="report.pdf",
            storage_backend="local",
        )
    )
    await asyncio.wait_for(storage.store_started.wait(), timeout=5)
    registration.cancel()
    storage.allow_store_completion.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(registration, timeout=5)
    assert storage.store_finished.is_set()
    assert storage.delete_called.is_set()
    assert storage.objects == {}
    persisted_assets = await db_session.scalars(
        select(FileAsset).where(FileAsset.project_id == project_id)
    )
    assert list(persisted_assets) == []
