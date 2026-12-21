from __future__ import annotations

import hashlib
import json
from typing import Any

DEFAULT_PAYLOAD_SCHEMA_VERSION = 1
DEFAULT_CANONICALIZATION_VERSION = 1


def canonical_artifact_bytes(
    payload: dict[str, Any],
    *,
    payload_schema_version: int = DEFAULT_PAYLOAD_SCHEMA_VERSION,
    canonicalization_version: int = DEFAULT_CANONICALIZATION_VERSION,
) -> bytes:
    versions = (payload_schema_version, canonicalization_version)
    if any(
        not isinstance(version, int) or isinstance(version, bool) or version <= 0
        for version in versions
    ):
        raise ValueError("Artifact hash versions must be positive integers.")
    envelope = {
        "payload_schema_version": payload_schema_version,
        "canonicalization_version": canonicalization_version,
        "payload": payload,
    }
    try:
        return json.dumps(
            envelope,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeEncodeError) as error:
        raise ValueError("Artifact payload cannot be canonically serialized.") from error


def canonical_artifact_sha256(
    payload: dict[str, Any],
    *,
    payload_schema_version: int = DEFAULT_PAYLOAD_SCHEMA_VERSION,
    canonicalization_version: int = DEFAULT_CANONICALIZATION_VERSION,
) -> str:
    return hashlib.sha256(
        canonical_artifact_bytes(
            payload,
            payload_schema_version=payload_schema_version,
            canonicalization_version=canonicalization_version,
        )
    ).hexdigest()
