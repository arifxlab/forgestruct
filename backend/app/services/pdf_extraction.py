import asyncio
import stat
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from backend.app.services.file_format_detection import (
    DetectedFileFormat,
    FileDetectionError,
    detect_file_format,
)


class PdfExtractionError(Exception):
    """Base exception for PDF extraction failures."""


class UnsupportedDocumentFormatError(PdfExtractionError):
    """Raised when the supplied file is not a supported PDF."""


class InvalidPdfError(PdfExtractionError):
    """Raised when the supplied file is not a readable PDF."""


class EncryptedPdfError(PdfExtractionError):
    """Raised when a PDF requires a password."""


@dataclass(frozen=True, slots=True)
class PdfPageText:
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class PdfMetadata:
    title: str | None
    author: str | None
    subject: str | None
    creator: str | None
    producer: str | None


@dataclass(frozen=True, slots=True)
class PdfExtractionResult:
    metadata: PdfMetadata
    page_count: int
    pages: tuple[PdfPageText, ...]


def _extract_pdf_sync(path: Path) -> PdfExtractionResult:
    """Extract metadata and text from a PDF without modifying the source."""

    try:
        file_stat = path.lstat()
    except OSError as exc:
        raise InvalidPdfError("The PDF source cannot be inspected.") from exc

    if not stat.S_ISREG(file_stat.st_mode):
        raise InvalidPdfError("The PDF source must be a regular file.")

    try:
        detection = detect_file_format(path)
    except FileDetectionError as exc:
        raise InvalidPdfError("The PDF source cannot be read.") from exc

    if detection.file_format != DetectedFileFormat.PDF:
        raise UnsupportedDocumentFormatError("The supplied file does not contain a PDF signature.")

    try:
        with path.open("rb") as source:
            reader = PdfReader(source, strict=False)

            if reader.is_encrypted:
                raise EncryptedPdfError("The PDF is encrypted and requires a password.")

            raw_metadata = reader.metadata

            metadata = PdfMetadata(
                title=raw_metadata.title if raw_metadata else None,
                author=raw_metadata.author if raw_metadata else None,
                subject=raw_metadata.subject if raw_metadata else None,
                creator=raw_metadata.creator if raw_metadata else None,
                producer=raw_metadata.producer if raw_metadata else None,
            )

            pages = tuple(
                PdfPageText(
                    page_number=index + 1,
                    text=page.extract_text() or "",
                )
                for index, page in enumerate(reader.pages)
            )

            return PdfExtractionResult(
                metadata=metadata,
                page_count=len(pages),
                pages=pages,
            )

    except EncryptedPdfError:
        raise
    except PdfReadError as exc:
        raise InvalidPdfError("The PDF structure could not be parsed.") from exc
    except (OSError, ValueError) as exc:
        raise InvalidPdfError("The PDF could not be extracted.") from exc


async def extract_pdf(path: Path) -> PdfExtractionResult:
    """Extract PDF contents without blocking the asynchronous event loop."""

    parser_task = asyncio.create_task(asyncio.to_thread(_extract_pdf_sync, path))
    try:
        return await asyncio.shield(parser_task)
    except asyncio.CancelledError:
        while not parser_task.done():
            try:
                await asyncio.shield(parser_task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        raise
