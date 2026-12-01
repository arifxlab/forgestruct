from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StoredObjectMetadata:
    """Verified metadata for an existing permanent storage object."""

    storage_key: str
    size_bytes: int
    sha256: str
