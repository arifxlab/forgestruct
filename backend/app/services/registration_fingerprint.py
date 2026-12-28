import hashlib
import json
from uuid import UUID


def build_registration_fingerprint(
    *,
    project_id: UUID,
    ingestion_batch_id: UUID | None,
    original_filename: str,
    original_extension: str | None,
    declared_media_type: str | None,
    size_bytes: int,
    sha256: str,
    storage_backend: str,
    relative_path: str | None = None,
) -> str:
    """Build a deterministic fingerprint for a normalized registration request.

    The staging key and idempotency key are deliberately excluded:
    staging is an implementation detail, while idempotency is the lookup key.
    """

    if not isinstance(project_id, UUID):
        raise ValueError("Project ID must be a UUID.")

    if ingestion_batch_id is not None and not isinstance(ingestion_batch_id, UUID):
        raise ValueError("Ingestion batch ID must be a UUID.")

    if not isinstance(original_filename, str) or not original_filename:
        raise ValueError("Original filename must be a non-empty string.")

    if original_extension is not None and not isinstance(original_extension, str):
        raise ValueError("Original extension must be a string or None.")

    if declared_media_type is not None and not isinstance(declared_media_type, str):
        raise ValueError("Declared media type must be a string or None.")

    if not isinstance(storage_backend, str) or not storage_backend:
        raise ValueError("Storage backend must be a non-empty string.")

    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
        raise ValueError("File size must be a non-negative integer.")

    if not isinstance(sha256, str) or len(sha256) != 64:
        raise ValueError("SHA-256 must contain exactly 64 hexadecimal characters.")

    try:
        int(sha256, 16)
    except ValueError as exc:
        raise ValueError("SHA-256 must be hexadecimal.") from exc

    payload: dict[str, str | int | None] = {
        "project_id": str(project_id),
        "ingestion_batch_id": (str(ingestion_batch_id) if ingestion_batch_id is not None else None),
        "original_filename": original_filename,
        "original_extension": original_extension,
        "declared_media_type": declared_media_type,
        "size_bytes": size_bytes,
        "sha256": sha256.lower(),
        "storage_backend": storage_backend,
    }

    # Left out when absent, so that keys used before batches existed still match their requests.
    if relative_path is not None:
        payload["relative_path"] = relative_path

    canonical_payload = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return hashlib.sha256(canonical_payload).hexdigest()
