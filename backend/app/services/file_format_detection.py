from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class DetectedFileFormat(StrEnum):
    PDF = "pdf"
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
    (b"PK\x03\x04", DetectedFileFormat.ZIP, "application/zip"),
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
