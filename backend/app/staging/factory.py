from backend.app.core.config import Settings
from backend.app.staging.local import LocalDurableStaging
from backend.app.staging.protocols import DurableStagingBackend


def create_staging_backend(settings: Settings) -> DurableStagingBackend:
    """Construct the local durable staging backend."""

    return LocalDurableStaging(
        root=settings.staging_local_path,
        min_free_bytes=settings.storage_min_free_bytes,
    )
