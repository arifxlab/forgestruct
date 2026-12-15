import hashlib
from pathlib import Path

import pytest
from backend.app.api.file_content import _verify_download_file


@pytest.mark.parametrize(
    ("expected_size", "expected_sha256", "maximum_size", "expected_result"),
    [
        (7, hashlib.sha256(b"content").hexdigest(), 7, True),
        (7, "0" * 64, 7, False),
        (6, hashlib.sha256(b"content").hexdigest(), 7, False),
        (7, hashlib.sha256(b"content").hexdigest(), 6, False),
        (-1, hashlib.sha256(b"content").hexdigest(), 7, False),
    ],
)
def test_download_integrity_requires_matching_size_digest_and_limit(
    tmp_path: Path,
    expected_size: int,
    expected_sha256: str,
    maximum_size: int,
    expected_result: bool,
) -> None:
    content_path = tmp_path / "download"
    content_path.write_bytes(b"content")

    assert (
        _verify_download_file(
            content_path,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
            maximum_size=maximum_size,
        )
        is expected_result
    )


def test_download_integrity_rejects_a_missing_temporary_file(tmp_path: Path) -> None:
    assert (
        _verify_download_file(
            tmp_path / "missing",
            expected_size=0,
            expected_sha256=hashlib.sha256(b"").hexdigest(),
            maximum_size=1,
        )
        is False
    )
