from backend.app.core.config import Settings
from backend.app.scanning.clamd import ClamdScanner
from backend.app.scanning.protocols import MalwareScanner


def create_malware_scanner(settings: Settings) -> MalwareScanner | None:
    """Return the configured scanner, or None where scanning is explicitly disabled."""

    if settings.malware_scanner == "disabled":
        return None
    return ClamdScanner(
        settings.clamd_host,
        settings.clamd_port,
        max_bytes=settings.malware_scan_max_bytes,
        timeout_seconds=settings.malware_scan_timeout_seconds,
    )
