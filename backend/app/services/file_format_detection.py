from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


class DetectedFileFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    ZIP = "zip"
    PNG = "png"
    JPEG = "jpeg"
    GIF = "gif"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class FileFormatDetection:
    file_format: DetectedFileFormat
    media_type: str | None


class FileDetectionError(Exception):
    """Raised when a file cannot be inspected for format detection."""


_SIGNATURES: tuple[tuple[bytes, DetectedFileFormat, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", DetectedFileFormat.PNG, "image/png"),
    (b"\xff\xd8\xff", DetectedFileFormat.JPEG, "image/jpeg"),
    (b"GIF87a", DetectedFileFormat.GIF, "image/gif"),
    (b"GIF89a", DetectedFileFormat.GIF, "image/gif"),
)

_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_DOCX_MAIN_PART_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)


def _is_docx_package(path: Path) -> bool:
    """Recognize a DOCX package by its required OOXML parts and content type."""

    try:
        with ZipFile(path) as archive:
            names = set(archive.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                return False

            content_types = archive.getinfo("[Content_Types].xml")
            if content_types.file_size > 1024 * 1024:
                return False
            root = ElementTree.fromstring(archive.read(content_types))
    except (BadZipFile, OSError, KeyError, ElementTree.ParseError):
        return False

    return any(
        element.attrib.get("PartName") == "/word/document.xml"
        and element.attrib.get("ContentType") == _DOCX_MAIN_PART_TYPE
        for element in root
    )


def detect_file_format(path: Path) -> FileFormatDetection:
    """Detect a file's format using its content rather than its filename."""

    try:
        with path.open("rb") as source:
            header = source.read(1024)
    except OSError as exc:
        raise FileDetectionError("Unable to read the file for format detection.") from exc

    if b"%PDF-" in header:
        return FileFormatDetection(
            file_format=DetectedFileFormat.PDF,
            media_type="application/pdf",
        )

    if header.startswith(b"PK\x03\x04"):
        if _is_docx_package(path):
            return FileFormatDetection(
                file_format=DetectedFileFormat.DOCX,
                media_type=_DOCX_MEDIA_TYPE,
            )
        return FileFormatDetection(
            file_format=DetectedFileFormat.ZIP,
            media_type="application/zip",
        )

    for signature, file_format, media_type in _SIGNATURES:
        if header.startswith(signature):
            return FileFormatDetection(
                file_format=file_format,
                media_type=media_type,
            )

    return FileFormatDetection(
        file_format=DetectedFileFormat.UNKNOWN,
        media_type=None,
    )
