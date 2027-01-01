import asyncio
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.authorization import require_file_asset_reader
from backend.app.core.config import Settings, get_settings
from backend.app.core.temporary_download import TemporaryFileResponse
from backend.app.db.session import get_db_session
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectNotFoundError

router = APIRouter(tags=["File Content"])


def _verify_download_file(
    path: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    maximum_size: int,
) -> bool:
    if expected_size < 0 or expected_size > maximum_size:
        return False

    try:
        if path.stat().st_size != expected_size:
            return False

        digest = hashlib.sha256()
        with path.open("rb") as content:
            for chunk in iter(lambda: content.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return False

    return digest.hexdigest() == expected_sha256


@router.get(
    "/{file_asset_id}/content",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_content_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))
    if asset is None or asset.status != FileAssetStatus.AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File content not found.",
        )

    storage_backend = asset.storage_backend
    storage_key = asset.storage_key
    filename = asset.original_filename
    sha256 = asset.sha256
    if storage_backend is None or storage_key is None or filename is None or sha256 is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File content is not available for download.",
        )

    storage = create_storage_backend_for(storage_backend, settings)
    if asset.size_bytes > settings.max_upload_size_bytes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File content failed integrity validation.",
        )

    try:
        stored_metadata = await storage.inspect(storage_key)
    except StorageObjectNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File content not found.",
        ) from None

    if (
        stored_metadata.storage_key != storage_key
        or stored_metadata.size_bytes != asset.size_bytes
        or stored_metadata.size_bytes > settings.max_upload_size_bytes
        or stored_metadata.sha256 != sha256
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File content failed integrity validation.",
        )

    # Sending can take a slow client minutes, and must not hold a database connection.
    await session.close()
    temporary_directory = TemporaryDirectory(prefix="forgestruct-file-content-download-")
    download_path = Path(temporary_directory.name) / "original"
    try:
        await storage.copy_to(storage_key, download_path)
    except StorageObjectNotFoundError:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File content not found.",
        ) from None
    except Exception:
        temporary_directory.cleanup()
        raise

    is_valid = await asyncio.to_thread(
        _verify_download_file,
        download_path,
        expected_size=asset.size_bytes,
        expected_sha256=sha256,
        maximum_size=settings.max_upload_size_bytes,
    )
    if not is_valid:
        temporary_directory.cleanup()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File content failed integrity validation.",
        )

    return TemporaryFileResponse(
        download_path,
        directory=temporary_directory,
        media_type="application/octet-stream",
        filename=filename,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
