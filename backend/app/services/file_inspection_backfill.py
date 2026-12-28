"""Identify and scan files that were registered before inspection existed."""

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from sqlalchemy import ColumnElement, and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import FileAssetStatus, MalwareScanStatus
from backend.app.models.file_asset import FileAsset
from backend.app.scanning.protocols import MalwareScanner, MalwareScannerUnavailableError
from backend.app.services.file_classification import classify_file
from backend.app.services.registration_inspection import ContentInspection
from backend.app.storage.protocols import StorageBackend

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class InspectionBackfillResult:
    inspected: int
    quarantined: int
    failed: int
    last_id: UUID | None


@dataclass(frozen=True, slots=True)
class _Candidate:
    file_asset_id: UUID
    storage_key: str
    extension: str | None
    sha256: str


async def inspect_registered_files(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    scanner: MalwareScanner | None,
    settings: Settings,
    *,
    limit: int,
    after_id: UUID | None = None,
) -> InspectionBackfillResult:
    """Inspect up to `limit` files in the order of their ids, starting after `after_id`.

    An infected file becomes unavailable for download and processing, but is not deleted. A file
    that cannot be examined stays unchanged, so it is found again by the next complete pass.
    """

    pending: ColumnElement[bool] = FileAsset.detected_format.is_(None)
    if scanner is not None:
        pending = or_(pending, FileAsset.scan_status == MalwareScanStatus.NOT_SCANNED)
    statement = select(FileAsset).where(
        and_(FileAsset.status == FileAssetStatus.AVAILABLE, FileAsset.storage_backend == "local"),
        pending,
    )
    if after_id is not None:
        statement = statement.where(FileAsset.id > after_id)
    async with session_factory() as session:
        candidates = [
            _Candidate(asset.id, asset.storage_key, asset.original_extension, asset.sha256)
            for asset in await session.scalars(statement.order_by(FileAsset.id).limit(limit))
            if asset.storage_key is not None and asset.sha256 is not None
        ]

    inspected = quarantined = failed = 0
    last_id = after_id
    for candidate in candidates:
        try:
            infected = await _inspect(session_factory, storage, scanner, settings, candidate)
        except MalwareScannerUnavailableError:
            # Every following file would fail in the same way.
            raise
        except Exception as error:
            failed += 1
            logger.warning(
                "A registered file could not be inspected",
                extra={
                    "event": "file_inspection_backfill_failed",
                    "file_asset_id": str(candidate.file_asset_id),
                    **describe_exception(error),
                },
            )
        else:
            inspected += 1
            quarantined += infected
        last_id = candidate.file_asset_id
    return InspectionBackfillResult(inspected, quarantined, failed, last_id)


def _sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


async def _inspect(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    scanner: MalwareScanner | None,
    settings: Settings,
    candidate: _Candidate,
) -> bool:
    with TemporaryDirectory(prefix="forgestruct-inspection-") as directory:
        path = Path(directory) / "content"
        await storage.copy_to(candidate.storage_key, path)
        if await asyncio.to_thread(_sha256, path) != candidate.sha256:
            raise ValueError("The stored content does not match its registered hash.")
        scan = await scanner.scan(path) if scanner is not None else None
        if scan is not None and scan.sha256 != candidate.sha256:
            raise ValueError("The scanned content does not match its registered hash.")
        classification = None
        if scan is None or not scan.infected:
            classification = await asyncio.to_thread(
                classify_file, path, extension=candidate.extension, settings=settings
            )
    inspection = ContentInspection(classification=classification, scan=scan)
    values = inspection.values()
    if inspection.infected:
        values["status"] = FileAssetStatus.QUARANTINED
    async with session_factory() as session, session.begin():
        updated = await session.scalar(
            update(FileAsset)
            .where(
                FileAsset.id == candidate.file_asset_id,
                FileAsset.status == FileAssetStatus.AVAILABLE,
            )
            .values(**values)
            .returning(FileAsset.id)
        )
    if inspection.infected and updated is not None:
        logger.warning(
            "Malware detected in a registered file; it is now quarantined",
            extra={
                "event": "file_asset_quarantined",
                "file_asset_id": str(candidate.file_asset_id),
                "signature": scan.signature if scan is not None else None,
            },
        )
    return inspection.infected and updated is not None
