import hashlib
import json

import pytest
from backend.app.services.reconstruction_artifact_hashing import (
    canonical_artifact_bytes,
    canonical_artifact_sha256,
)


def test_artifact_hash_uses_versioned_canonical_envelope() -> None:
    payload = {"unicode": "café", "nested": {"b": 2, "a": 1}}
    envelope = {
        "payload_schema_version": 3,
        "canonicalization_version": 2,
        "payload": payload,
    }
    expected_bytes = json.dumps(
        envelope,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")

    assert (
        canonical_artifact_bytes(payload, payload_schema_version=3, canonicalization_version=2)
        == expected_bytes
    )
    assert (
        canonical_artifact_sha256(payload, payload_schema_version=3, canonicalization_version=2)
        == hashlib.sha256(expected_bytes).hexdigest()
    )
    assert (
        canonical_artifact_sha256(payload, payload_schema_version=4, canonicalization_version=2)
        != hashlib.sha256(expected_bytes).hexdigest()
    )
    assert (
        canonical_artifact_sha256(payload, payload_schema_version=3, canonicalization_version=3)
        != hashlib.sha256(expected_bytes).hexdigest()
    )


@pytest.mark.parametrize("payload", [{"number": float("nan")}, {"number": float("inf")}])
def test_artifact_hash_rejects_non_finite_numbers(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="canonically serialized"):
        canonical_artifact_sha256(payload)


@pytest.mark.parametrize(
    ("payload_schema_version", "canonicalization_version"), [(0, 1), (1, 0), (-1, 1)]
)
def test_artifact_hash_rejects_non_positive_versions(
    payload_schema_version: int, canonicalization_version: int
) -> None:
    with pytest.raises(ValueError, match="positive integers"):
        canonical_artifact_sha256(
            {},
            payload_schema_version=payload_schema_version,
            canonicalization_version=canonicalization_version,
        )
