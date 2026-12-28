"""Identify what a registered file really is, from its content instead of its name.

This is deliberately wider than detect_file_format, which decides only what the processors accept.
"""

import csv
import io
import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from backend.app.core.config import Settings
from backend.app.services.file_format_detection import DetectedFileFormat, detect_file_format
from backend.app.services.zip_archive_safety import preflight_zip_archive

_TEXT_SAMPLE_BYTES = 64 * 1024
_MAX_JSON_BYTES = 8 * 1024 * 1024


class FileCategory(StrEnum):
    DOCUMENT = "document"
    SPREADSHEET = "spreadsheet"
    PRESENTATION = "presentation"
    TEXT = "text"
    DATA = "data"
    IMAGE = "image"
    AUDIO_VIDEO = "audio_video"
    ARCHIVE = "archive"
    EXECUTABLE = "executable"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class FileClassification:
    file_format: str
    media_type: str | None
    category: FileCategory
    extension_mismatch: bool


_CATEGORY_BY_FORMAT = {
    "pdf": FileCategory.DOCUMENT,
    "docx": FileCategory.DOCUMENT,
    "rtf": FileCategory.DOCUMENT,
    "ole": FileCategory.DOCUMENT,
    "odt": FileCategory.DOCUMENT,
    "xlsx": FileCategory.SPREADSHEET,
    "xlsm": FileCategory.SPREADSHEET,
    "xltx": FileCategory.SPREADSHEET,
    "xlsb": FileCategory.SPREADSHEET,
    "ods": FileCategory.SPREADSHEET,
    "pptx": FileCategory.PRESENTATION,
    "odp": FileCategory.PRESENTATION,
    "txt": FileCategory.TEXT,
    "html": FileCategory.TEXT,
    "csv": FileCategory.DATA,
    "json": FileCategory.DATA,
    "xml": FileCategory.DATA,
    "sqlite": FileCategory.DATA,
    "zip": FileCategory.ARCHIVE,
    "gzip": FileCategory.ARCHIVE,
    "7z": FileCategory.ARCHIVE,
    "rar": FileCategory.ARCHIVE,
    "bzip2": FileCategory.ARCHIVE,
    "xz": FileCategory.ARCHIVE,
    "tar": FileCategory.ARCHIVE,
    "png": FileCategory.IMAGE,
    "jpeg": FileCategory.IMAGE,
    "gif": FileCategory.IMAGE,
    "bmp": FileCategory.IMAGE,
    "tiff": FileCategory.IMAGE,
    "webp": FileCategory.IMAGE,
    "wav": FileCategory.AUDIO_VIDEO,
    "mp4": FileCategory.AUDIO_VIDEO,
    "exe": FileCategory.EXECUTABLE,
    "elf": FileCategory.EXECUTABLE,
}

# Extensions that make a claim about the format. Every other extension claims nothing, so it can
# never be a mismatch. Text has countless extensions and is therefore checked the other way round.
_FORMATS_BY_EXTENSION = {
    ".pdf": {"pdf"},
    ".docx": {"docx"},
    ".xlsx": {"xlsx"},
    ".xlsm": {"xlsm"},
    ".xltx": {"xltx"},
    ".xlsb": {"xlsb"},
    ".pptx": {"pptx"},
    ".odt": {"odt"},
    ".ods": {"ods"},
    ".odp": {"odp"},
    ".doc": {"ole", "rtf"},
    ".xls": {"ole"},
    ".ppt": {"ole"},
    ".msg": {"ole"},
    ".rtf": {"rtf"},
    ".zip": {"zip"},
    ".gz": {"gzip"},
    ".tgz": {"gzip"},
    ".7z": {"7z"},
    ".rar": {"rar"},
    ".bz2": {"bzip2"},
    ".xz": {"xz"},
    ".tar": {"tar"},
    ".png": {"png"},
    ".jpg": {"jpeg"},
    ".jpeg": {"jpeg"},
    ".gif": {"gif"},
    ".bmp": {"bmp"},
    ".tif": {"tiff"},
    ".tiff": {"tiff"},
    ".webp": {"webp"},
    ".wav": {"wav"},
    ".mp4": {"mp4"},
    ".exe": {"exe"},
    ".dll": {"exe"},
    ".json": {"json"},
    ".xml": {"xml"},
    ".sqlite": {"sqlite"},
}
_TEXT_FORMATS = {"txt", "csv", "json", "xml", "html"}
_TEXT_EXTENSIONS = {".txt", ".csv", ".tsv", ".md", ".log", ".html", ".htm", ".py", ".js", ".ts"}

_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole", "application/x-ole-storage"),
    (b"{\\rtf", "rtf", "application/rtf"),
    (b"\x1f\x8b", "gzip", "application/gzip"),
    (b"7z\xbc\xaf\x27\x1c", "7z", "application/x-7z-compressed"),
    (b"Rar!\x1a\x07", "rar", "application/vnd.rar"),
    (b"BZh", "bzip2", "application/x-bzip2"),
    (b"\xfd7zXZ\x00", "xz", "application/x-xz"),
    (b"II*\x00", "tiff", "image/tiff"),
    (b"MM\x00*", "tiff", "image/tiff"),
    (b"\x7fELF", "elf", "application/x-executable"),
    (b"SQLite format 3\x00", "sqlite", "application/vnd.sqlite3"),
)
_OPEN_DOCUMENT_TYPES = {
    b"application/vnd.oasis.opendocument.text": "odt",
    b"application/vnd.oasis.opendocument.spreadsheet": "ods",
    b"application/vnd.oasis.opendocument.presentation": "odp",
}


def _identify_binary(header: bytes) -> tuple[str, str] | None:
    for signature, file_format, media_type in _SIGNATURES:
        if header.startswith(signature):
            return file_format, media_type
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webp", "image/webp"
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if header[4:8] == b"ftyp":
        return "mp4", "video/mp4"
    # Two letters alone are too weak for these; both formats fix more of the header.
    if header.startswith(b"BM") and header[6:10] == b"\0\0\0\0" and len(header) > 14:
        return "bmp", "image/bmp"
    if header.startswith(b"MZ"):
        offset = int.from_bytes(header[60:64], "little")
        if header[offset : offset + 4] == b"PE\0\0" or offset >= len(header):
            return "exe", "application/vnd.microsoft.portable-executable"
    if header[257:262] == b"ustar":
        return "tar", "application/x-tar"
    return None


def _identify_zip_package(header: bytes) -> tuple[str, str] | None:
    """Name packages whose first member identifies them, without opening the archive."""

    if header[30:38] == b"mimetype":
        size = int.from_bytes(header[18:22], "little")
        extra_length = int.from_bytes(header[28:30], "little")
        start = 38 + extra_length
        file_format = _OPEN_DOCUMENT_TYPES.get(header[start : start + size])
        if file_format is not None:
            return file_format, header[start : start + size].decode("ascii")
    return None


def _identify_text(path: Path, size: int, extension: str | None) -> tuple[str, str]:
    with path.open("rb") as source:
        raw = source.read(_TEXT_SAMPLE_BYTES)
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    sample = raw.decode(encoding, errors="ignore")
    start = sample.lstrip()[:200].lower()
    if start.startswith(("<!doctype html", "<html")):
        return "html", "text/html"
    if start.startswith("<?xml"):
        return "xml", "application/xml"
    if start.startswith(("{", "[")) and size <= _MAX_JSON_BYTES:
        try:
            json.loads(path.read_text(encoding=encoding))
        except (ValueError, RecursionError):
            pass
        else:
            return "json", "application/json"
    # Prose can look like a table, so consistent columns count only together with the name.
    if extension in {".csv", ".tsv"} and _has_consistent_columns(
        sample, complete=size <= len(raw), delimiters="\t" if extension == ".tsv" else ",;\t|"
    ):
        return "csv", "text/csv"
    return "txt", "text/plain"


def _has_consistent_columns(sample: str, *, complete: bool, delimiters: str) -> bool:
    lines = sample.splitlines(keepends=True)
    if not complete:
        lines = lines[:-1]
    for delimiter in delimiters:
        try:
            rows = csv.reader(io.StringIO("".join(lines)), delimiter=delimiter, strict=True)
            widths = {len(row) for row in rows if row}
        except csv.Error:
            continue
        if len(widths) == 1 and widths.pop() > 1:
            return True
    return False


def _mismatches(file_format: str, extension: str | None) -> bool:
    if extension is None:
        return False
    if extension in _TEXT_EXTENSIONS:
        return file_format not in _TEXT_FORMATS
    claimed = _FORMATS_BY_EXTENSION.get(extension)
    return claimed is not None and file_format not in claimed


def classify_file(
    path: Path, *, extension: str | None, settings: Settings | None = None
) -> FileClassification:
    """Identify and classify a file. An unrecognized format is a valid answer, not an error."""

    size = path.stat().st_size
    detection = detect_file_format(path, settings=settings)
    file_format, media_type = detection.file_format.value, detection.media_type
    if size == 0:
        # An empty file contradicts no text extension, but it is not a valid PDF either.
        file_format, media_type = "empty", None
        mismatch = extension in _FORMATS_BY_EXTENSION
        return FileClassification(file_format, media_type, FileCategory.UNKNOWN, mismatch)

    with path.open("rb") as source:
        header = source.read(4096)
    refined: tuple[str, str] | None = None
    if detection.file_format in (DetectedFileFormat.UNKNOWN, DetectedFileFormat.TXT):
        refined = _identify_binary(header)
    if refined is None and detection.file_format == DetectedFileFormat.TXT:
        refined = _identify_text(path, size, extension)
    if detection.file_format == DetectedFileFormat.ZIP:
        refined = _identify_zip_package(header) or _identify_presentation(path)
    if refined is not None:
        file_format, media_type = refined

    return FileClassification(
        file_format=file_format,
        media_type=media_type,
        category=_CATEGORY_BY_FORMAT.get(file_format, FileCategory.UNKNOWN),
        extension_mismatch=_mismatches(file_format, extension),
    )


def _identify_presentation(path: Path) -> tuple[str, str] | None:
    """Look for a presentation in the central directory names only; nothing is decompressed."""

    try:
        names = preflight_zip_archive(
            path,
            max_input_bytes=512 * 1024 * 1024,
            max_entries=20_000,
            max_expanded_bytes=4 * 1024 * 1024 * 1024,
            max_member_bytes=4 * 1024 * 1024 * 1024,
        ).names
    except (OSError, ValueError):
        return None
    if {"[Content_Types].xml", "ppt/presentation.xml"} <= names:
        return (
            "pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
    return None
