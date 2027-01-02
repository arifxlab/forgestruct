"""Bounded, non-extracting inspection of software project uploads."""

import hashlib
import json
import stat
import struct
import time
import unicodedata
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from backend.app.core.config import Settings
from backend.app.services.zip_archive_safety import (
    ZipArchiveDuplicateEntryError,
    ZipArchiveLimitExceeded,
    ZipArchivePreflightError,
    preflight_zip_archive,
    zip_member_name,
)

_CHUNK_SIZE = 1024 * 1024
_ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"PK\x01\x02")
_SOURCE_FILE_TYPES = {
    ".asm": "assembly",
    ".bash": "shell",
    ".c": "c",
    ".cc": "cpp",
    ".cjs": "javascript",
    ".conf": "configuration",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".cxx": "cpp",
    ".dart": "dart",
    ".dockerfile": "dockerfile",
    ".ex": "elixir",
    ".exs": "elixir",
    ".go": "go",
    ".gradle": "gradle",
    ".graphql": "graphql",
    ".h": "c-header",
    ".hpp": "cpp-header",
    ".html": "html",
    ".ini": "configuration",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".jsx": "javascript-react",
    ".kt": "kotlin",
    ".kts": "kotlin-script",
    ".less": "less",
    ".lua": "lua",
    ".md": "markdown",
    ".mjs": "javascript",
    ".php": "php",
    ".pl": "perl",
    ".properties": "properties",
    ".ps1": "powershell",
    ".py": "python",
    ".pyi": "python-stub",
    ".rb": "ruby",
    ".rs": "rust",
    ".sass": "sass",
    ".scala": "scala",
    ".sc": "scala",
    ".scss": "scss",
    ".sh": "shell",
    ".sql": "sql",
    ".swift": "swift",
    ".toml": "toml",
    ".ts": "typescript",
    ".tsx": "typescript-react",
    ".txt": "text",
    ".vue": "vue",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".zsh": "shell",
}
_SOURCE_FILE_NAMES = {
    "cmakelists.txt": "cmake",
    "dockerfile": "dockerfile",
    ".dockerignore": "text",
    ".editorconfig": "text",
    ".gitattributes": "text",
    ".gitignore": "text",
    "makefile": "makefile",
    "package.json": "json",
    "pyproject.toml": "toml",
    "requirements.txt": "text",
}
_STATIC_ASSET_SUFFIXES = {
    ".avif",
    ".bmp",
    ".eot",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".mp3",
    ".mp4",
    ".otf",
    ".png",
    ".svg",
    ".ttf",
    ".wav",
    ".webm",
    ".webp",
    ".woff",
    ".woff2",
}
_MAGIC_FILE_TYPES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
}


class ProjectInventoryError(ValueError):
    """Base class for permanent project inventory input errors."""


class ProjectInventoryLimitError(ProjectInventoryError):
    """Raised when an upload exceeds a configured inventory bound."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class ProjectInventoryInvalidArchiveError(ProjectInventoryError):
    """Raised when a ZIP is malformed or contains an unsafe structure."""


class ProjectInventoryUnsupportedFileError(ProjectInventoryError):
    """Raised when an individual upload is not a supported project file."""


class ProjectInventoryIntegrityError(ProjectInventoryError):
    """Raised when stored upload bytes differ from registered provenance."""


@dataclass(frozen=True, slots=True)
class ProjectInventoryEntry:
    path: str
    size_bytes: int
    sha256: str
    file_type: str


@dataclass(frozen=True, slots=True)
class ProjectInventoryTextFile:
    path: str
    content: bytes | None
    limitation: str | None


@dataclass(frozen=True, slots=True)
class ProjectInventoryContentFile:
    path: str
    content: bytes


@dataclass(frozen=True, slots=True)
class ProjectInventoryResult:
    source_sha256: str
    source_format: str
    inventory_sha256: str
    file_count: int
    total_bytes: int
    entries: tuple[ProjectInventoryEntry, ...]
    text_files: tuple[ProjectInventoryTextFile, ...] = ()
    contents: tuple[ProjectInventoryContentFile, ...] = ()

    def as_payload(self) -> dict[str, object]:
        return {
            "version": 1,
            "source_sha256": self.source_sha256,
            "source_format": self.source_format,
            "inventory_sha256": self.inventory_sha256,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "entries": [asdict(entry) for entry in self.entries],
        }


def supported_project_file(
    filename: str,
    *,
    include_static_assets: bool = False,
    include_htm: bool = False,
) -> bool:
    """Return whether the filename is an explicitly supported project input."""

    basename = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip().casefold()
    suffix = Path(basename).suffix.casefold()
    return (
        basename.endswith(".zip")
        or basename in _SOURCE_FILE_NAMES
        or suffix in _SOURCE_FILE_TYPES
        or (include_static_assets and suffix in _STATIC_ASSET_SUFFIXES)
        or (include_htm and suffix == ".htm")
    )


def _read_source_metadata(
    path: Path,
    *,
    max_bytes: int,
    expected_size_bytes: int,
    expected_sha256: str,
    deadline_monotonic: float | None = None,
) -> tuple[int, str, bytes]:
    _check_inventory_deadline(deadline_monotonic)
    try:
        source_stat = path.lstat()
    except OSError as exc:
        raise ProjectInventoryIntegrityError("Stored source cannot be inspected.") from exc
    if not stat.S_ISREG(source_stat.st_mode):
        raise ProjectInventoryIntegrityError("Stored source is not a regular file.")
    if source_stat.st_size > max_bytes:
        raise ProjectInventoryLimitError("compressed")

    digest = hashlib.sha256()
    prefix = bytearray()
    actual_size = 0
    try:
        with path.open("rb") as source:
            while chunk := source.read(_CHUNK_SIZE):
                _check_inventory_deadline(deadline_monotonic)
                actual_size += len(chunk)
                if actual_size > max_bytes:
                    raise ProjectInventoryLimitError("compressed")
                digest.update(chunk)
                if len(prefix) < 8192:
                    prefix.extend(chunk[: 8192 - len(prefix)])
    except ProjectInventoryError:
        raise
    except OSError as exc:
        raise ProjectInventoryIntegrityError("Stored source cannot be read.") from exc

    source_sha256 = digest.hexdigest()
    if actual_size != expected_size_bytes or source_sha256 != expected_sha256:
        raise ProjectInventoryIntegrityError("Stored source does not match registered metadata.")
    return actual_size, source_sha256, bytes(prefix)


def _normalize_member_path(name: str, *, is_directory: bool, max_depth: int) -> str:
    if not isinstance(name, str) or not name or "\\" in name or name.startswith("/"):
        raise ProjectInventoryInvalidArchiveError("ZIP member path is not a safe relative path.")
    if name.endswith("/") != is_directory:
        raise ProjectInventoryInvalidArchiveError("ZIP member path conflicts with its entry type.")

    raw_parts = name[:-1].split("/") if is_directory else name.split("/")
    if not raw_parts or len(raw_parts) > max_depth:
        raise ProjectInventoryLimitError("nesting")

    parts: list[str] = []
    for raw_part in raw_parts:
        part = unicodedata.normalize("NFC", raw_part)
        reserved_name = part.split(".", maxsplit=1)[0].casefold()
        if (
            not part
            or part in {".", ".."}
            or ":" in part
            or part.endswith((".", " "))
            or reserved_name in _WINDOWS_RESERVED_NAMES
            or any(ord(character) < 32 or ord(character) == 127 for character in part)
        ):
            raise ProjectInventoryInvalidArchiveError("ZIP member path contains an unsafe segment.")
        parts.append(part)
    return "/".join(parts)


def normalize_project_inventory_path(path: str, *, max_depth: int) -> str:
    """Normalize and validate a relative file path with the inventory path rules."""

    return _normalize_member_path(path, is_directory=False, max_depth=max_depth)


def _check_inventory_deadline(deadline_monotonic: float | None) -> None:
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        raise ProjectInventoryLimitError("time")


def _register_archive_path(
    normalized_path: str,
    *,
    is_directory: bool,
    nodes: dict[str, tuple[str, str]],
    explicit_directories: set[str],
) -> None:
    parts = normalized_path.split("/")
    for index in range(1, len(parts)):
        parent = "/".join(parts[:index])
        key = parent.casefold()
        existing = nodes.get(key)
        if existing is None:
            nodes[key] = (parent, "directory")
        elif existing != (parent, "directory"):
            raise ProjectInventoryInvalidArchiveError("ZIP entries contain conflicting paths.")

    key = normalized_path.casefold()
    existing = nodes.get(key)
    if existing is not None:
        if (
            is_directory
            and existing == (normalized_path, "directory")
            and key not in explicit_directories
        ):
            explicit_directories.add(key)
            return
        raise ProjectInventoryInvalidArchiveError(
            "ZIP entries contain duplicate or conflicting paths."
        )

    nodes[key] = (normalized_path, "directory" if is_directory else "file")
    if is_directory:
        explicit_directories.add(key)


def _detect_file_type(filename: str, prefix: bytes) -> str:
    for signature, file_type in _MAGIC_FILE_TYPES:
        if prefix.startswith(signature):
            return file_type
    if prefix.startswith(_ZIP_SIGNATURES):
        return "application/zip"
    if b"\x00" in prefix:
        return "binary"

    basename = filename.rsplit("/", maxsplit=1)[-1].casefold()
    if basename in _SOURCE_FILE_NAMES:
        return _SOURCE_FILE_NAMES[basename]
    suffix = Path(basename).suffix.casefold()
    if suffix in _SOURCE_FILE_TYPES:
        return _SOURCE_FILE_TYPES[suffix]
    return "text"


def _hash_single_file(
    path: Path,
    *,
    filename: str,
    size_bytes: int,
    max_file_bytes: int,
    deadline_monotonic: float | None = None,
    capture_text: bool = False,
    max_text_bytes: int = 0,
    capture_all_contents: bool = False,
    max_total_content_bytes: int = 0,
) -> tuple[ProjectInventoryEntry, bytes | None, bytes | None]:
    _check_inventory_deadline(deadline_monotonic)
    if size_bytes > max_file_bytes:
        raise ProjectInventoryLimitError("file")
    if capture_all_contents and size_bytes > max_total_content_bytes:
        raise ProjectInventoryLimitError("captured_content")
    digest = hashlib.sha256()
    actual_size = 0
    prefix = bytearray()
    capture_content = capture_all_contents or (capture_text and size_bytes <= max_text_bytes)
    content = bytearray() if capture_content else None
    try:
        with path.open("rb") as source:
            while chunk := source.read(_CHUNK_SIZE):
                _check_inventory_deadline(deadline_monotonic)
                actual_size += len(chunk)
                if actual_size > max_file_bytes:
                    raise ProjectInventoryLimitError("file")
                digest.update(chunk)
                if len(prefix) < 8192:
                    prefix.extend(chunk[: 8192 - len(prefix)])
                if content is not None and actual_size <= size_bytes:
                    content.extend(chunk)
                elif content is not None:
                    content = None
    except ProjectInventoryError:
        raise
    except OSError as exc:
        raise ProjectInventoryIntegrityError("Stored source cannot be read.") from exc
    if actual_size != size_bytes:
        raise ProjectInventoryIntegrityError("Stored source size changed during inventory.")
    content_bytes = bytes(content) if content is not None else None
    return (
        ProjectInventoryEntry(
            path=filename,
            size_bytes=actual_size,
            sha256=digest.hexdigest(),
            file_type=_detect_file_type(filename, bytes(prefix)),
        ),
        content_bytes if capture_text else None,
        content_bytes if capture_all_contents else None,
    )


def _zip_member_type(info: ZipInfo) -> str:
    mode = info.external_attr >> 16
    member_type = stat.S_IFMT(mode)
    dos_attributes = info.external_attr & 0xFFFF
    if dos_attributes & 0x0400:
        raise ProjectInventoryInvalidArchiveError("ZIP reparse-point entries are unsupported.")
    if member_type == stat.S_IFLNK:
        raise ProjectInventoryInvalidArchiveError("ZIP symbolic links are unsupported.")
    if member_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
        raise ProjectInventoryInvalidArchiveError(
            "ZIP special files and hard links are unsupported."
        )
    is_directory = info.is_dir()
    if member_type == stat.S_IFDIR and not is_directory:
        raise ProjectInventoryInvalidArchiveError("ZIP directory metadata is inconsistent.")
    if member_type == stat.S_IFREG and is_directory:
        raise ProjectInventoryInvalidArchiveError("ZIP file metadata is inconsistent.")
    return "directory" if is_directory else "file"


def _read_zip_member(
    archive: ZipFile,
    info: ZipInfo,
    *,
    max_member_bytes: int,
    remaining_archive_bytes: int,
    deadline_monotonic: float | None = None,
    capture_content: bool = False,
) -> tuple[ProjectInventoryEntry, int, bytes | None]:
    _check_inventory_deadline(deadline_monotonic)
    if info.file_size > max_member_bytes:
        raise ProjectInventoryLimitError("file")
    digest = hashlib.sha256()
    actual_size = 0
    prefix = bytearray()
    content = bytearray() if capture_content else None
    try:
        with archive.open(info) as source:
            while chunk := source.read(_CHUNK_SIZE):
                _check_inventory_deadline(deadline_monotonic)
                actual_size += len(chunk)
                if actual_size > max_member_bytes:
                    raise ProjectInventoryLimitError("file")
                if actual_size > remaining_archive_bytes:
                    raise ProjectInventoryLimitError("uncompressed")
                digest.update(chunk)
                if len(prefix) < 8192:
                    prefix.extend(chunk[: 8192 - len(prefix)])
                if content is not None and actual_size <= info.file_size:
                    content.extend(chunk)
                elif content is not None:
                    content = None
    except ProjectInventoryError:
        raise
    except (
        BadZipFile,
        OSError,
        RuntimeError,
        EOFError,
        struct.error,
        UnicodeError,
        ValueError,
        zlib.error,
    ) as exc:
        raise ProjectInventoryInvalidArchiveError(
            "ZIP member data is malformed or corrupt."
        ) from exc
    if actual_size != info.file_size:
        raise ProjectInventoryInvalidArchiveError("ZIP member size does not match its metadata.")
    return (
        ProjectInventoryEntry(
            path=zip_member_name(info),
            size_bytes=actual_size,
            sha256=digest.hexdigest(),
            file_type=_detect_file_type(zip_member_name(info), bytes(prefix)),
        ),
        actual_size,
        bytes(content) if content is not None else None,
    )


def _inventory_zip(
    path: Path,
    *,
    settings: Settings,
    deadline_monotonic: float | None = None,
    capture_text_suffixes: frozenset[str] = frozenset(),
    max_text_file_bytes: int = 0,
    max_total_text_bytes: int = 0,
    capture_all_contents: bool = False,
    max_total_content_bytes: int = 0,
) -> tuple[
    tuple[ProjectInventoryEntry, ...],
    int,
    tuple[ProjectInventoryTextFile, ...],
    tuple[ProjectInventoryContentFile, ...],
]:
    _check_inventory_deadline(deadline_monotonic)
    try:
        preflight = preflight_zip_archive(
            path,
            max_input_bytes=settings.project_inventory_max_archive_compressed_bytes,
            max_entries=settings.project_inventory_max_archive_entries,
            max_expanded_bytes=settings.project_inventory_max_archive_uncompressed_bytes,
            max_member_bytes=settings.project_inventory_max_file_bytes,
            deadline_monotonic=deadline_monotonic,
        )
    except ZipArchiveLimitExceeded as exc:
        limit = {
            "input": "compressed",
            "expanded": "uncompressed",
            "member": "file",
            "entries": "entries",
            "central_directory": "entries",
            "member_name": "path",
            "time": "time",
        }.get(exc.limit, "archive")
        raise ProjectInventoryLimitError(limit) from exc
    except (ZipArchivePreflightError, ZipArchiveDuplicateEntryError) as exc:
        raise ProjectInventoryInvalidArchiveError("ZIP structure is malformed or unsafe.") from exc

    _check_inventory_deadline(deadline_monotonic)
    try:
        with ZipFile(path) as archive:
            infos = archive.infolist()
            if (
                len(infos) != preflight.entry_count
                or frozenset(map(zip_member_name, infos)) != preflight.names
            ):
                raise ProjectInventoryInvalidArchiveError("ZIP entry count is inconsistent.")

            nodes: dict[str, tuple[str, str]] = {}
            explicit_directories: set[str] = set()
            header_offsets: set[int] = set()
            files: list[ZipInfo] = []
            for info in infos:
                _check_inventory_deadline(deadline_monotonic)
                kind = _zip_member_type(info)
                normalized_path = _normalize_member_path(
                    zip_member_name(info),
                    is_directory=kind == "directory",
                    max_depth=settings.project_inventory_max_nesting_depth,
                )
                _register_archive_path(
                    normalized_path,
                    is_directory=kind == "directory",
                    nodes=nodes,
                    explicit_directories=explicit_directories,
                )
                if info.header_offset in header_offsets:
                    raise ProjectInventoryInvalidArchiveError("ZIP entries share a local header.")
                header_offsets.add(info.header_offset)
                if info.flag_bits & (0x0001 | 0x0040 | 0x2000):
                    raise ProjectInventoryInvalidArchiveError(
                        "Encrypted ZIP entries are unsupported."
                    )
                if info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                    raise ProjectInventoryInvalidArchiveError(
                        "ZIP compression method is unsupported."
                    )
                if info.file_size < 0 or info.compress_size < 0:
                    raise ProjectInventoryInvalidArchiveError("ZIP entry sizes are invalid.")
                if info.compress_size > preflight.input_bytes:
                    raise ProjectInventoryInvalidArchiveError(
                        "ZIP entry compressed size is invalid."
                    )
                if kind == "directory":
                    if info.file_size != 0 or info.compress_size != 0:
                        raise ProjectInventoryInvalidArchiveError(
                            "ZIP directory entries must be empty."
                        )
                    continue
                files.append(info)

            if header_offsets and min(header_offsets) != 0:
                raise ProjectInventoryInvalidArchiveError(
                    "Prefixed self-extracting ZIPs are unsupported."
                )
            if len(files) > settings.project_inventory_max_files:
                raise ProjectInventoryLimitError("files")

            entries: list[ProjectInventoryEntry] = []
            text_files: list[ProjectInventoryTextFile] = []
            contents: list[ProjectInventoryContentFile] = []
            expanded_bytes = 0
            captured_text_bytes = 0
            captured_content_bytes = 0
            for info in files:
                _check_inventory_deadline(deadline_monotonic)
                normalized_path = unicodedata.normalize("NFC", zip_member_name(info))
                is_text_candidate = Path(normalized_path).suffix.casefold() in capture_text_suffixes
                limitation = None
                capture_text = False
                if is_text_candidate:
                    if info.file_size > max_text_file_bytes:
                        limitation = "parser_file_bytes"
                    elif info.file_size + captured_text_bytes > max_total_text_bytes:
                        limitation = "parser_total_bytes"
                    else:
                        capture_text = True
                if capture_all_contents and (
                    info.file_size + captured_content_bytes > max_total_content_bytes
                ):
                    raise ProjectInventoryLimitError("captured_content")
                entry, actual_size, content = _read_zip_member(
                    archive,
                    info,
                    max_member_bytes=settings.project_inventory_max_file_bytes,
                    remaining_archive_bytes=(
                        settings.project_inventory_max_archive_uncompressed_bytes - expanded_bytes
                    ),
                    deadline_monotonic=deadline_monotonic,
                    capture_content=capture_text or capture_all_contents,
                )
                expanded_bytes += actual_size
                if capture_text:
                    captured_text_bytes += actual_size
                if capture_all_contents:
                    captured_content_bytes += actual_size
                    if content is None:
                        raise ProjectInventoryIntegrityError(
                            "A bounded source-content capture is incomplete."
                        )
                    contents.append(
                        ProjectInventoryContentFile(path=normalized_path, content=content)
                    )
                if is_text_candidate:
                    text_files.append(
                        ProjectInventoryTextFile(
                            path=normalized_path,
                            content=content if capture_text else None,
                            limitation=limitation,
                        )
                    )
                entries.append(
                    ProjectInventoryEntry(
                        path=normalized_path,
                        size_bytes=entry.size_bytes,
                        sha256=entry.sha256,
                        file_type=entry.file_type,
                    )
                )
            if expanded_bytes != preflight.expanded_bytes:
                raise ProjectInventoryInvalidArchiveError("ZIP expanded size is inconsistent.")
    except ProjectInventoryError:
        raise
    except (
        BadZipFile,
        OSError,
        RuntimeError,
        EOFError,
        struct.error,
        UnicodeError,
        ValueError,
        zlib.error,
    ) as exc:
        raise ProjectInventoryInvalidArchiveError("ZIP structure is malformed or corrupt.") from exc

    return (
        tuple(sorted(entries, key=lambda entry: entry.path)),
        expanded_bytes,
        tuple(sorted(text_files, key=lambda text_file: text_file.path)),
        tuple(sorted(contents, key=lambda content: content.path)),
    )


def build_project_inventory(
    path: Path,
    *,
    original_filename: str,
    expected_size_bytes: int,
    expected_sha256: str,
    settings: Settings,
    deadline_monotonic: float | None = None,
    allow_static_assets: bool = False,
    allow_htm: bool = False,
    capture_text_suffixes: frozenset[str] = frozenset(),
    max_text_file_bytes: int = 0,
    max_total_text_bytes: int = 0,
    capture_all_contents: bool = False,
    max_total_content_bytes: int = 0,
) -> ProjectInventoryResult:
    """Inspect an upload and return a deterministic inventory without extracting it."""

    _check_inventory_deadline(deadline_monotonic)

    basename = original_filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not supported_project_file(
        basename,
        include_static_assets=allow_static_assets,
        include_htm=allow_htm,
    ):
        raise ProjectInventoryUnsupportedFileError("The uploaded file type is unsupported.")

    filename_is_zip = basename.casefold().endswith(".zip")
    max_input_bytes = max(
        settings.project_inventory_max_archive_compressed_bytes,
        settings.project_inventory_max_single_file_bytes,
    )
    input_size, source_sha256, prefix = _read_source_metadata(
        path,
        max_bytes=max_input_bytes,
        expected_size_bytes=expected_size_bytes,
        expected_sha256=expected_sha256,
        deadline_monotonic=deadline_monotonic,
    )
    is_archive = filename_is_zip or prefix.startswith(_ZIP_SIGNATURES)

    if is_archive:
        if input_size > settings.project_inventory_max_archive_compressed_bytes:
            raise ProjectInventoryLimitError("compressed")
        source_format = "zip"
        entries, total_bytes, text_files, contents = _inventory_zip(
            path,
            settings=settings,
            deadline_monotonic=deadline_monotonic,
            capture_text_suffixes=capture_text_suffixes,
            max_text_file_bytes=max_text_file_bytes,
            max_total_text_bytes=max_total_text_bytes,
            capture_all_contents=capture_all_contents,
            max_total_content_bytes=max_total_content_bytes,
        )
    else:
        if input_size > settings.project_inventory_max_single_file_bytes:
            raise ProjectInventoryLimitError("file")
        filename = _normalize_member_path(
            basename,
            is_directory=False,
            max_depth=settings.project_inventory_max_nesting_depth,
        )
        text_candidate = Path(filename).suffix.casefold() in capture_text_suffixes
        text_limitation = None
        capture_text = False
        if text_candidate:
            if input_size > max_text_file_bytes:
                text_limitation = "parser_file_bytes"
            elif input_size > max_total_text_bytes:
                text_limitation = "parser_total_bytes"
            else:
                capture_text = True
        entry, content, source_content = _hash_single_file(
            path,
            filename=filename,
            size_bytes=input_size,
            max_file_bytes=settings.project_inventory_max_single_file_bytes,
            deadline_monotonic=deadline_monotonic,
            capture_text=capture_text,
            max_text_bytes=max_text_file_bytes,
            capture_all_contents=capture_all_contents,
            max_total_content_bytes=max_total_content_bytes,
        )
        if entry.sha256 != source_sha256:
            raise ProjectInventoryIntegrityError("Stored source changed during inventory.")
        source_format = "file"
        entries = (entry,)
        total_bytes = entry.size_bytes
        text_files = (
            (
                ProjectInventoryTextFile(
                    path=filename,
                    content=content,
                    limitation=text_limitation,
                ),
            )
            if text_candidate
            else ()
        )
        contents = (
            (ProjectInventoryContentFile(path=filename, content=source_content),)
            if source_content is not None
            else ()
        )

    _read_source_metadata(
        path,
        max_bytes=max_input_bytes,
        expected_size_bytes=expected_size_bytes,
        expected_sha256=source_sha256,
        deadline_monotonic=deadline_monotonic,
    )

    entries = tuple(sorted(entries, key=lambda entry: entry.path))
    inventory_content = {
        "version": 1,
        "source_sha256": source_sha256,
        "source_format": source_format,
        "entries": [asdict(entry) for entry in entries],
    }
    canonical_inventory = json.dumps(
        inventory_content,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return ProjectInventoryResult(
        source_sha256=source_sha256,
        source_format=source_format,
        inventory_sha256=hashlib.sha256(canonical_inventory).hexdigest(),
        file_count=len(entries),
        total_bytes=total_bytes,
        entries=entries,
        text_files=text_files,
        contents=contents,
    )
