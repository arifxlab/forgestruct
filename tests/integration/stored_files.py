"""Give a test an available file without going through upload, inspection and the worker."""

import asyncio
import hashlib
from pathlib import Path
from uuid import UUID, uuid4

from backend.app.models.enums import (
    FileAssetStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession


async def store_file(
    session: AsyncSession,
    storage: LocalStorageBackend,
    path: Path,
    *,
    project_id: UUID,
    original_filename: str,
    declared_media_type: str,
) -> FileAsset:
    content = await asyncio.to_thread(path.read_bytes)
    storage_key = str(uuid4())
    await storage.store(path, storage_key)
    async with session.begin():
        asset = FileAsset(
            project_id=project_id,
            original_filename=original_filename,
            original_extension=Path(original_filename).suffix,
            declared_media_type=declared_media_type,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_backend="local",
            storage_key=storage_key,
            status=FileAssetStatus.AVAILABLE,
        )
        session.add(asset)
        await session.flush()
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=storage_key,
                size_bytes=len(content),
                file_asset_id=asset.id,
                state=StorageWriteIntentState.PUBLISHED,
                write_started_at=func.clock_timestamp(),
                published_at=func.clock_timestamp(),
            )
        )
    return asset
