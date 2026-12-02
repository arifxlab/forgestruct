from uuid import uuid4

import pytest
from backend.app.services.registration_fingerprint import (
    build_registration_fingerprint,
)


def build_fingerprint(**overrides: object) -> str:
    values: dict[str, object] = {
        "project_id": uuid4(),
        "ingestion_batch_id": None,
        "original_filename": "report.pdf",
        "original_extension": ".pdf",
        "declared_media_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": "a" * 64,
        "storage_backend": "local",
    }
    values.update(overrides)

    return build_registration_fingerprint(**values)  # type: ignore[arg-type]


def test_fingerprint_is_deterministic() -> None:
    project_id = uuid4()
    values = {
        "project_id": project_id,
        "ingestion_batch_id": None,
        "original_filename": "report.pdf",
        "original_extension": ".pdf",
        "declared_media_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": "a" * 64,
        "storage_backend": "local",
    }

    first = build_registration_fingerprint(**values)
    second = build_registration_fingerprint(**values)

    assert first == second


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("original_filename", "different.pdf"),
        ("original_extension", ".txt"),
        ("declared_media_type", "text/plain"),
        ("size_bytes", 2048),
        ("sha256", "b" * 64),
        ("storage_backend", "s3"),
    ],
)
def test_fingerprint_changes_when_registration_metadata_changes(
    field: str,
    changed_value: object,
) -> None:
    project_id = uuid4()
    values: dict[str, object] = {
        "project_id": project_id,
        "ingestion_batch_id": None,
        "original_filename": "report.pdf",
        "original_extension": ".pdf",
        "declared_media_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": "a" * 64,
        "storage_backend": "local",
    }

    changed_values = {**values, field: changed_value}

    assert build_registration_fingerprint(**values) != (
        build_registration_fingerprint(**changed_values)
    )


def test_fingerprint_changes_when_project_changes() -> None:
    assert build_fingerprint(project_id=uuid4()) != build_fingerprint(project_id=uuid4())


def test_fingerprint_changes_when_batch_changes() -> None:
    assert build_fingerprint() != build_fingerprint(ingestion_batch_id=uuid4())


def test_fingerprint_normalizes_sha256_case() -> None:
    project_id = uuid4()
    lowercase = build_fingerprint(
        project_id=project_id,
        sha256="a" * 64,
    )
    uppercase = build_fingerprint(
        project_id=project_id,
        sha256="A" * 64,
    )

    assert lowercase == uppercase


@pytest.mark.parametrize(
    "invalid_digest",
    [
        "",
        "a" * 63,
        "a" * 65,
        "g" * 64,
    ],
)
def test_fingerprint_rejects_invalid_sha256(invalid_digest: str) -> None:
    with pytest.raises(ValueError):
        build_fingerprint(sha256=invalid_digest)


def test_fingerprint_rejects_negative_size() -> None:
    with pytest.raises(ValueError):
        build_fingerprint(size_bytes=-1)


@pytest.mark.parametrize("invalid_size", [True, False, -1, 1.5, "1024"])
def test_fingerprint_rejects_invalid_size_types(invalid_size: object) -> None:
    with pytest.raises(ValueError):
        build_fingerprint(size_bytes=invalid_size)


@pytest.mark.parametrize("invalid_digest", [None, 123, True, [], {}])
def test_fingerprint_rejects_non_string_sha256(invalid_digest: object) -> None:
    with pytest.raises(ValueError):
        build_fingerprint(sha256=invalid_digest)
