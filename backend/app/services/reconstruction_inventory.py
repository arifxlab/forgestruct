"""Bounded multi-source inventory coordination for reconstruction jobs."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.reconstruction import (
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionProject,
)
from backend.app.services.project_inventory import (
    ProjectInventoryEntry,
    ProjectInventoryError,
    ProjectInventoryInvalidArchiveError,
    ProjectInventoryLimitError,
    ProjectInventoryResult,
    ProjectInventoryUnsupportedFileError,
    normalize_project_inventory_path,
)
from backend.app.services.project_inventory_admission import (
    ProjectInventoryAssetError,
    inventory_file_asset,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionJobNotFoundError,
    normalize_source_path,
    normalize_source_role,
    reconstruction_source_manifest_sha256,
)


class ReconstructionInventoryError(Exception):
    """Base error for reconstruction source-set inventory."""


class ReconstructionInventoryIntegrityError(ReconstructionInventoryError):
    """A pinned source identity, hash, or ownership invariant no longer holds."""


class ReconstructionInventoryInputError(ReconstructionInventoryError):
    """A source is malformed, unsupported, or unsafe to inventory."""


class ReconstructionInventoryLimitError(ReconstructionInventoryError):
    """A configured source-set inventory limit was exceeded."""

    def __init__(self, limit: str, *, source_path: str | None = None) -> None:
        super().__init__(f"Reconstruction inventory limit exceeded: {limit}.")
        self.limit = limit
        self.source_path = source_path


class ReconstructionInventoryPathConflictError(ReconstructionInventoryError):
    """Two source entries map to a conflicting normalized logical path."""

    def __init__(self, logical_path: str) -> None:
        super().__init__("Source entries conflict in the normalized logical namespace.")
        self.logical_path = logical_path


@dataclass(frozen=True, slots=True)
class ReconstructionInventorySource:
    file_asset_id: UUID
    source_path: str
    role: str
    source_filename: str
    source_sha256: str
    source_size_bytes: int
    source_format: str
    inventory_sha256: str
    file_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class ReconstructionInventoryEntry:
    file_asset_id: UUID
    source_path: str
    role: str
    source_entry_path: str
    logical_path: str
    size_bytes: int
    sha256: str
    file_type: str


@dataclass(frozen=True, slots=True)
class ReconstructionInventoryTextFile:
    file_asset_id: UUID
    source_path: str
    role: str
    source_entry_path: str
    logical_path: str
    source_root: str
    content: bytes | None
    limitation: str | None


@dataclass(frozen=True, slots=True)
class ReconstructionInventoryContent:
    file_asset_id: UUID
    source_path: str
    role: str
    source_entry_path: str
    logical_path: str
    size_bytes: int
    sha256: str
    content: bytes


@dataclass(frozen=True, slots=True)
class ReconstructionInventoryResult:
    reconstruction_job_id: UUID
    manifest_sha256: str
    sources: tuple[ReconstructionInventorySource, ...]
    entries: tuple[ReconstructionInventoryEntry, ...]
    file_count: int
    total_input_bytes: int
    total_expanded_bytes: int
    max_path_depth: int
    text_files: tuple[ReconstructionInventoryTextFile, ...] = ()
    contents: tuple[ReconstructionInventoryContent, ...] = ()


@dataclass(frozen=True, slots=True)
class _SourceSnapshot:
    file_asset_id: UUID
    source_path: str
    role: str
    source_filename: str
    source_sha256: str
    source_size_bytes: int


_PARSER_TEXT_SUFFIXES = frozenset({".css", ".htm", ".html", ".json"})
_FRONTEND_SOURCE_TEXT_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".ts", ".tsx"})


def _check_deadline(deadline_monotonic: float, *, source_path: str | None = None) -> None:
    if time.monotonic() >= deadline_monotonic:
        raise ReconstructionInventoryLimitError("time", source_path=source_path)


def _logical_path(
    source: _SourceSnapshot,
    inventory: ProjectInventoryResult,
    entry: ProjectInventoryEntry,
    *,
    max_depth: int,
) -> str:
    if inventory.source_format == "zip":
        archive_parent = PurePosixPath(source.source_path).parent
        path = (archive_parent / PurePosixPath(entry.path)).as_posix()
    else:
        path = source.source_path
    return normalize_project_inventory_path(path, max_depth=max_depth)


def _register_logical_path(
    registry: dict[str, tuple[str, str]],
    logical_path: str,
) -> None:
    parts = logical_path.split("/")
    for index in range(1, len(parts)):
        directory = "/".join(parts[:index])
        key = directory.casefold()
        existing = registry.get(key)
        if existing is not None and existing != (directory, "directory"):
            raise ReconstructionInventoryPathConflictError(directory)
        registry[key] = (directory, "directory")

    key = logical_path.casefold()
    if key in registry:
        raise ReconstructionInventoryPathConflictError(logical_path)
    registry[key] = (logical_path, "file")


async def _load_pinned_sources(
    session: AsyncSession,
    reconstruction_job_id: UUID,
    *,
    settings: Settings,
    deadline_monotonic: float,
) -> tuple[str, tuple[_SourceSnapshot, ...]]:
    _check_deadline(deadline_monotonic)
    if session.in_transaction():
        raise RuntimeError("Reconstruction inventory requires an inactive session transaction.")

    async with session.begin():
        job_row = (
            await session.execute(
                select(
                    ReconstructionJob.source_count,
                    ReconstructionJob.manifest_sha256,
                    ReconstructionProject.project_id,
                )
                .join(
                    ReconstructionProject,
                    ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
                )
                .where(ReconstructionJob.id == reconstruction_job_id)
            )
        ).one_or_none()
        if job_row is None:
            raise ReconstructionJobNotFoundError("Reconstruction job not found.")
        _check_deadline(deadline_monotonic)

        if job_row.source_count > settings.reconstruction_inventory_max_sources:
            raise ReconstructionInventoryLimitError("sources")

        rows = (
            (
                await session.execute(
                    select(
                        ReconstructionJobSource.file_asset_id.label("source_asset_id"),
                        ReconstructionJobSource.source_path,
                        ReconstructionJobSource.role,
                        ReconstructionJobSource.source_filename,
                        ReconstructionJobSource.source_sha256,
                        ReconstructionJobSource.source_size_bytes,
                        FileAsset.id.label("registered_asset_id"),
                        FileAsset.project_id.label("registered_project_id"),
                        FileAsset.status.label("asset_status"),
                        FileAsset.original_filename.label("asset_filename"),
                        FileAsset.sha256.label("asset_sha256"),
                        FileAsset.size_bytes.label("asset_size_bytes"),
                        FileAsset.storage_backend.label("asset_storage_backend"),
                        FileAsset.storage_key.label("asset_storage_key"),
                    )
                    .outerjoin(FileAsset, FileAsset.id == ReconstructionJobSource.file_asset_id)
                    .where(ReconstructionJobSource.reconstruction_job_id == reconstruction_job_id)
                    .order_by(
                        ReconstructionJobSource.source_path, ReconstructionJobSource.file_asset_id
                    )
                )
            )
            .mappings()
            .all()
        )

        if len(rows) != job_row.source_count:
            raise ReconstructionInventoryIntegrityError(
                "The persisted source count does not match the pinned source manifest."
            )

        manifest_entries: list[dict[str, str | int]] = []
        snapshots: list[_SourceSnapshot] = []
        total_input_bytes = 0
        for row in rows:
            _check_deadline(deadline_monotonic, source_path=row["source_path"])
            asset_id = row["source_asset_id"]
            source_path = row["source_path"]
            role = row["role"]
            source_filename = row["source_filename"]
            source_sha256 = row["source_sha256"]
            source_size_bytes = row["source_size_bytes"]
            if row["registered_asset_id"] is None:
                raise ReconstructionInventoryIntegrityError(
                    "A pinned source asset no longer exists."
                )
            if row["registered_project_id"] != job_row.project_id:
                raise ReconstructionInventoryIntegrityError(
                    "A pinned source asset does not belong to the parent project."
                )
            if (
                row["asset_status"] != FileAssetStatus.AVAILABLE
                or row["asset_filename"] != source_filename
                or row["asset_sha256"] != source_sha256
                or row["asset_size_bytes"] != source_size_bytes
                or not row["asset_storage_backend"]
                or not row["asset_storage_key"]
            ):
                raise ReconstructionInventoryIntegrityError(
                    "A registered source no longer matches its pinned manifest entry."
                )
            try:
                normalized_path = normalize_source_path(source_path)
                normalized_role = normalize_source_role(role)
            except (TypeError, ValueError) as exc:
                raise ReconstructionInventoryIntegrityError(
                    "A pinned source path or role is invalid."
                ) from exc
            if (
                normalized_path != source_path
                or normalized_role != role
                or source_size_bytes < 0
                or len(source_sha256) != 64
            ):
                raise ReconstructionInventoryIntegrityError(
                    "A pinned source manifest entry is not canonical."
                )

            manifest_entries.append(
                {
                    "file_asset_id": str(asset_id),
                    "source_path": source_path,
                    "role": role,
                    "source_filename": source_filename,
                    "source_sha256": source_sha256,
                    "source_size_bytes": source_size_bytes,
                }
            )
            snapshots.append(
                _SourceSnapshot(
                    file_asset_id=asset_id,
                    source_path=source_path,
                    role=role,
                    source_filename=source_filename,
                    source_sha256=source_sha256,
                    source_size_bytes=source_size_bytes,
                )
            )
            total_input_bytes += source_size_bytes
            if total_input_bytes > settings.reconstruction_inventory_max_total_input_bytes:
                raise ReconstructionInventoryLimitError("input_bytes", source_path=source_path)

        if reconstruction_source_manifest_sha256(manifest_entries) != job_row.manifest_sha256:
            raise ReconstructionInventoryIntegrityError(
                "The source entries do not match the reconstruction job manifest hash."
            )

    snapshots.sort(key=lambda source: (source.source_path.casefold(), source.file_asset_id))
    return job_row.manifest_sha256, tuple(snapshots)


async def coordinate_reconstruction_inventory(
    session: AsyncSession,
    reconstruction_job_id: UUID,
    settings: Settings | None = None,
    *,
    include_frontend_source_text: bool = False,
    include_source_contents: bool = False,
) -> ReconstructionInventoryResult:
    """Inventory every pinned source and aggregate it into one bounded logical namespace."""

    effective_settings = settings or get_settings()
    deadline = time.monotonic() + effective_settings.reconstruction_inventory_timeout_seconds
    manifest_sha256, sources = await _load_pinned_sources(
        session,
        reconstruction_job_id,
        settings=effective_settings,
        deadline_monotonic=deadline,
    )
    total_input_bytes = sum(source.source_size_bytes for source in sources)
    if total_input_bytes > effective_settings.reconstruction_inventory_max_total_input_bytes:
        raise ReconstructionInventoryLimitError("input_bytes")

    inventory_sources: list[ReconstructionInventorySource] = []
    inventory_entries: list[ReconstructionInventoryEntry] = []
    inventory_text_files: list[ReconstructionInventoryTextFile] = []
    inventory_contents: list[ReconstructionInventoryContent] = []
    capture_text_suffixes = _PARSER_TEXT_SUFFIXES
    if include_frontend_source_text:
        capture_text_suffixes = capture_text_suffixes | _FRONTEND_SOURCE_TEXT_SUFFIXES
    path_registry: dict[str, tuple[str, str]] = {}
    total_files = 0
    total_expanded_bytes = 0
    total_parser_bytes = 0
    total_content_bytes = 0
    max_path_depth = 0

    for source in sources:
        _check_deadline(deadline, source_path=source.source_path)
        try:
            inventory = await inventory_file_asset(
                session,
                source.file_asset_id,
                effective_settings,
                deadline_monotonic=deadline,
                allow_static_assets=True,
                allow_htm=True,
                capture_text_suffixes=capture_text_suffixes,
                max_text_file_bytes=(
                    effective_settings.reconstruction_inventory_max_parser_file_bytes
                ),
                max_total_text_bytes=(
                    effective_settings.reconstruction_inventory_max_parser_total_bytes
                    - total_parser_bytes
                ),
                capture_all_contents=include_source_contents,
                max_total_content_bytes=(
                    effective_settings.reconstruction_inventory_max_generation_content_bytes
                    - total_content_bytes
                ),
            )
        except ProjectInventoryLimitError as exc:
            raise ReconstructionInventoryLimitError(
                exc.limit, source_path=source.source_path
            ) from exc
        except ProjectInventoryAssetError as exc:
            raise ReconstructionInventoryIntegrityError(
                "A pinned source asset became unavailable during inventory."
            ) from exc
        except ProjectInventoryInvalidArchiveError as exc:
            raise ReconstructionInventoryInputError(
                "A source archive is malformed or contains an unsafe entry."
            ) from exc
        except ProjectInventoryUnsupportedFileError as exc:
            raise ReconstructionInventoryInputError(
                "A source file type is unsupported by project inventory."
            ) from exc
        except ProjectInventoryError as exc:
            raise ReconstructionInventoryIntegrityError(
                "A registered source failed integrity validation during inventory."
            ) from exc
        _check_deadline(deadline, source_path=source.source_path)

        if inventory.source_sha256 != source.source_sha256 or inventory.file_count != len(
            inventory.entries
        ):
            raise ReconstructionInventoryIntegrityError(
                "The temporary inventory copy does not match the pinned source identity."
            )
        if (
            inventory.file_count + total_files
            > effective_settings.reconstruction_inventory_max_files
        ):
            raise ReconstructionInventoryLimitError("files", source_path=source.source_path)
        if (
            inventory.total_bytes + total_expanded_bytes
            > effective_settings.reconstruction_inventory_max_total_expanded_bytes
        ):
            raise ReconstructionInventoryLimitError(
                "expanded_bytes", source_path=source.source_path
            )

        inventory_sources.append(
            ReconstructionInventorySource(
                file_asset_id=source.file_asset_id,
                source_path=source.source_path,
                role=source.role,
                source_filename=source.source_filename,
                source_sha256=inventory.source_sha256,
                source_size_bytes=source.source_size_bytes,
                source_format=inventory.source_format,
                inventory_sha256=inventory.inventory_sha256,
                file_count=inventory.file_count,
                total_bytes=inventory.total_bytes,
            )
        )
        entries_by_path = {entry.path: entry for entry in inventory.entries}
        contents_by_path = {content.path: content for content in inventory.contents}
        for text_file in inventory.text_files:
            source_entry = entries_by_path.get(text_file.path)
            if source_entry is None:
                raise ReconstructionInventoryIntegrityError(
                    "Bounded parser evidence does not match the inventory entries."
                )
            try:
                logical_path = _logical_path(
                    source,
                    inventory,
                    source_entry,
                    max_depth=effective_settings.reconstruction_inventory_max_path_depth,
                )
            except ProjectInventoryLimitError as exc:
                raise ReconstructionInventoryLimitError(
                    exc.limit, source_path=source.source_path
                ) from exc
            except ProjectInventoryError as exc:
                raise ReconstructionInventoryInputError(
                    "A parser input maps to an unsafe logical path."
                ) from exc
            if text_file.content is not None:
                total_parser_bytes += len(text_file.content)
                if total_parser_bytes > (
                    effective_settings.reconstruction_inventory_max_parser_total_bytes
                ):
                    raise ReconstructionInventoryLimitError(
                        "parser_total_bytes", source_path=source.source_path
                    )
            inventory_text_files.append(
                ReconstructionInventoryTextFile(
                    file_asset_id=source.file_asset_id,
                    source_path=source.source_path,
                    role=source.role,
                    source_entry_path=text_file.path,
                    logical_path=logical_path,
                    source_root=(
                        ""
                        if PurePosixPath(source.source_path).parent.as_posix() == "."
                        else PurePosixPath(source.source_path).parent.as_posix()
                    ),
                    content=text_file.content,
                    limitation=text_file.limitation,
                )
            )
        for entry in inventory.entries:
            try:
                logical_path = _logical_path(
                    source,
                    inventory,
                    entry,
                    max_depth=effective_settings.reconstruction_inventory_max_path_depth,
                )
            except ProjectInventoryLimitError as exc:
                raise ReconstructionInventoryLimitError(
                    exc.limit, source_path=source.source_path
                ) from exc
            except ProjectInventoryError as exc:
                raise ReconstructionInventoryInputError(
                    "A source entry maps to an unsafe logical path."
                ) from exc
            _register_logical_path(path_registry, logical_path)
            max_path_depth = max(max_path_depth, len(logical_path.split("/")))
            inventory_entries.append(
                ReconstructionInventoryEntry(
                    file_asset_id=source.file_asset_id,
                    source_path=source.source_path,
                    role=source.role,
                    source_entry_path=entry.path,
                    logical_path=logical_path,
                    size_bytes=entry.size_bytes,
                    sha256=entry.sha256,
                    file_type=entry.file_type,
                )
            )
            if include_source_contents:
                source_content = contents_by_path.get(entry.path)
                if source_content is None:
                    raise ReconstructionInventoryIntegrityError(
                        "A source entry is missing its bounded byte capture."
                    )
                if (
                    len(source_content.content) != entry.size_bytes
                    or hashlib.sha256(source_content.content).hexdigest() != entry.sha256
                ):
                    raise ReconstructionInventoryIntegrityError(
                        "Captured source bytes do not match the verified inventory entry."
                    )
                total_content_bytes += len(source_content.content)
                if (
                    total_content_bytes
                    > effective_settings.reconstruction_inventory_max_generation_content_bytes
                ):
                    raise ReconstructionInventoryLimitError(
                        "generation_content_bytes", source_path=source.source_path
                    )
                inventory_contents.append(
                    ReconstructionInventoryContent(
                        file_asset_id=source.file_asset_id,
                        source_path=source.source_path,
                        role=source.role,
                        source_entry_path=entry.path,
                        logical_path=logical_path,
                        size_bytes=entry.size_bytes,
                        sha256=entry.sha256,
                        content=source_content.content,
                    )
                )

        total_files += inventory.file_count
        total_expanded_bytes += inventory.total_bytes

    inventory_entries.sort(
        key=lambda entry: (
            entry.logical_path.casefold(),
            entry.logical_path,
            str(entry.file_asset_id),
        )
    )
    inventory_text_files.sort(
        key=lambda text_file: (
            text_file.logical_path.casefold(),
            text_file.logical_path,
            str(text_file.file_asset_id),
        )
    )
    inventory_contents.sort(
        key=lambda content: (
            content.logical_path.casefold(),
            content.logical_path,
            str(content.file_asset_id),
        )
    )
    return ReconstructionInventoryResult(
        reconstruction_job_id=reconstruction_job_id,
        manifest_sha256=manifest_sha256,
        sources=tuple(inventory_sources),
        entries=tuple(inventory_entries),
        file_count=total_files,
        total_input_bytes=total_input_bytes,
        total_expanded_bytes=total_expanded_bytes,
        max_path_depth=max_path_depth,
        text_files=tuple(inventory_text_files),
        contents=tuple(inventory_contents),
    )
