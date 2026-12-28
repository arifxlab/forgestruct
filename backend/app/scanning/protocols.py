from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class MalwareScanError(RuntimeError):
    """Base error for a scan that produced no verdict. It never means that a file is clean."""


class MalwareScannerUnavailableError(MalwareScanError):
    """The scanner could not be reached or did not answer, so the scan should be tried later."""


class MalwareScanIncompleteError(MalwareScanError):
    """The scanner could not examine the whole file, and trying again would not change that."""


@dataclass(frozen=True, slots=True)
class MalwareScanReport:
    """A verdict about exactly the bytes whose SHA-256 is given."""

    infected: bool
    engine: str
    signature: str | None
    sha256: str


class MalwareScanner(Protocol):
    async def scan(self, path: Path) -> MalwareScanReport:
        """Examine a complete file, or raise MalwareScanError if there is no verdict."""
        ...

    async def check(self) -> str:
        """Return the engine version, or raise MalwareScannerUnavailableError."""
        ...
