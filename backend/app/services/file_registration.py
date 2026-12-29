"""Errors and metadata rules shared by every way of registering a file."""

from pathlib import Path


class FileRegistrationError(Exception):
    """Base exception for file registration failures."""


class ProjectNotFoundError(FileRegistrationError):
    """Raised when the requested project does not exist."""


class ProjectArchivedError(FileRegistrationError):
    """Raised when files are registered against an archived project."""


class IngestionBatchNotFoundError(FileRegistrationError):
    """Raised when the batch does not belong to the requested project."""


class IngestionBatchNotWritableError(FileRegistrationError):
    """Raised when the ingestion batch cannot accept additional files."""


class InvalidFileMetadataError(FileRegistrationError):
    """Raised when supplied file metadata violates domain constraints."""


def _validate_metadata(
    original_filename: str,
    declared_media_type: str | None,
    storage_backend: str,
) -> tuple[str, str | None, str | None, str]:
    """Validate and normalize metadata before performing storage operations."""
    if not isinstance(original_filename, str):
        raise InvalidFileMetadataError("Original filename must be a string.")
    filename = original_filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1].strip()
    if not filename or filename in {".", ".."}:
        raise InvalidFileMetadataError("Original filename must be a valid filename.")
    if "\x00" in filename:
        raise InvalidFileMetadataError("Original filename must not contain null bytes.")
    if len(filename) > 255:
        raise InvalidFileMetadataError("Original filename exceeds 255 characters.")
    extension = Path(filename).suffix.lower() or None
    if extension is not None and len(extension) > 32:
        raise InvalidFileMetadataError("File extension exceeds 32 characters.")
    if declared_media_type is not None and not isinstance(declared_media_type, str):
        raise InvalidFileMetadataError("Declared media type must be a string.")
    media_type = (
        declared_media_type.strip() if declared_media_type and declared_media_type.strip() else None
    )
    if media_type is not None and len(media_type) > 150:
        raise InvalidFileMetadataError("Declared media type exceeds 150 characters.")
    if not isinstance(storage_backend, str):
        raise InvalidFileMetadataError("Storage backend must be a string.")
    backend = storage_backend.strip()
    if not backend or len(backend) > 30:
        raise InvalidFileMetadataError("Storage backend must contain 1 to 30 characters.")
    return filename, extension, media_type, backend
