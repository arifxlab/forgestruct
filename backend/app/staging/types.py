from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class StagedObject:
    """Immutable metadata for a durably published staging object."""

    staging_key: str
    path: Path
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class StagingObjectMetadata:
    """Verified content metadata for a ready staging object."""

    staging_key: str
    size_bytes: int
    sha256: str
