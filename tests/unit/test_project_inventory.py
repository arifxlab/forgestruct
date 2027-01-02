import hashlib
import stat
import struct
import zlib
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_BZIP2, ZipFile, ZipInfo

import pytest
from backend.app.core.config import get_settings
from backend.app.services.project_inventory import (
    ProjectInventoryIntegrityError,
    ProjectInventoryInvalidArchiveError,
    ProjectInventoryLimitError,
    ProjectInventoryUnsupportedFileError,
    build_project_inventory,
)


def build_zip(entries: list[tuple[str | ZipInfo, bytes]]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return output.getvalue()


def inventory(
    path: Path,
    content: bytes,
    *,
    filename: str = "project.zip",
    settings=None,
):
    return build_project_inventory(
        path,
        original_filename=filename,
        expected_size_bytes=len(content),
        expected_sha256=hashlib.sha256(content).hexdigest(),
        settings=settings or get_settings(),
    )


def test_zip_inventory_is_sorted_hashed_and_does_not_change_the_source(tmp_path: Path) -> None:
    content = build_zip(
        [
            ("src/zeta.py", b"print('zeta')\n"),
            ("README.md", b"A project"),
            ("src/alpha.py", b"print('alpha')\n"),
        ]
    )
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    result = inventory(path, content)

    assert [entry.path for entry in result.entries] == ["README.md", "src/alpha.py", "src/zeta.py"]
    assert [entry.file_type for entry in result.entries] == ["markdown", "python", "python"]
    assert result.file_count == 3
    assert result.total_bytes == sum(
        len(value)
        for _, value in [
            ("src/zeta.py", b"print('zeta')\n"),
            ("README.md", b"A project"),
            ("src/alpha.py", b"print('alpha')\n"),
        ]
    )
    assert result.entries[1].sha256 == hashlib.sha256(b"print('alpha')\n").hexdigest()
    assert len(result.inventory_sha256) == 64
    assert path.read_bytes() == content


def test_individual_supported_project_file_is_inventoried(tmp_path: Path) -> None:
    content = b"const answer: number = 42;\n"
    path = tmp_path / "source.bin"
    path.write_bytes(content)

    result = inventory(path, content, filename="main.ts")

    assert result.source_format == "file"
    assert result.file_count == 1
    assert result.entries[0].path == "main.ts"
    assert result.entries[0].file_type == "typescript"
    assert result.entries[0].sha256 == hashlib.sha256(content).hexdigest()


def test_static_assets_require_explicit_reconstruction_opt_in(tmp_path: Path) -> None:
    content = b"\x89PNG\r\n\x1a\nstatic-image"
    path = tmp_path / "favicon.png"
    path.write_bytes(content)
    arguments = {
        "original_filename": "favicon.png",
        "expected_size_bytes": len(content),
        "expected_sha256": hashlib.sha256(content).hexdigest(),
        "settings": get_settings(),
    }

    with pytest.raises(ProjectInventoryUnsupportedFileError):
        build_project_inventory(path, **arguments)

    result = build_project_inventory(path, **arguments, allow_static_assets=True)

    assert result.file_count == 1
    assert result.entries[0].file_type == "image/png"


def test_htm_support_is_reconstruction_only(tmp_path: Path) -> None:
    content = b"<html><body>short extension</body></html>"
    path = tmp_path / "index.htm"
    path.write_bytes(content)
    arguments = {
        "original_filename": "index.htm",
        "expected_size_bytes": len(content),
        "expected_sha256": hashlib.sha256(content).hexdigest(),
        "settings": get_settings(),
    }

    with pytest.raises(ProjectInventoryUnsupportedFileError):
        build_project_inventory(path, **arguments)

    result = build_project_inventory(path, **arguments, allow_htm=True)

    assert result.file_count == 1
    assert result.entries[0].path == "index.htm"


def test_source_contents_are_captured_only_with_bounded_reconstruction_opt_in(
    tmp_path: Path,
) -> None:
    html_content = b"<html><body>page</body></html>"
    image_content = b"\x89PNG\r\n\x1a\nimage-bytes"
    archive_content = build_zip(
        [
            ("index.html", html_content),
            ("assets/logo.png", image_content),
        ]
    )
    path = tmp_path / "project.zip"
    path.write_bytes(archive_content)
    arguments = {
        "original_filename": "project.zip",
        "expected_size_bytes": len(archive_content),
        "expected_sha256": hashlib.sha256(archive_content).hexdigest(),
        "settings": get_settings(),
        "allow_static_assets": True,
        "allow_htm": True,
    }

    default_result = build_project_inventory(path, **arguments)
    assert default_result.contents == ()

    result = build_project_inventory(
        path,
        **arguments,
        capture_all_contents=True,
        max_total_content_bytes=len(html_content) + len(image_content),
    )

    assert {item.path: item.content for item in result.contents} == {
        "assets/logo.png": image_content,
        "index.html": html_content,
    }
    assert result.text_files == ()

    with pytest.raises(ProjectInventoryLimitError, match="captured_content"):
        build_project_inventory(
            path,
            **arguments,
            capture_all_contents=True,
            max_total_content_bytes=len(html_content) + len(image_content) - 1,
        )


def test_inventory_stops_when_its_optional_deadline_is_expired(tmp_path: Path) -> None:
    content = b"<html></html>"
    path = tmp_path / "index.html"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryLimitError, match="time"):
        build_project_inventory(
            path,
            original_filename="index.html",
            expected_size_bytes=len(content),
            expected_sha256=hashlib.sha256(content).hexdigest(),
            settings=get_settings(),
            deadline_monotonic=0.0,
        )


def test_unsupported_individual_file_is_rejected(tmp_path: Path) -> None:
    content = b"opaque"
    path = tmp_path / "opaque.bin"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryUnsupportedFileError):
        inventory(path, content, filename="opaque.bin")


@pytest.mark.parametrize("name", ["../escape.py", "/absolute.py", "C:/drive.py", "src\\escape.py"])
def test_zip_traversal_and_ambiguous_paths_are_rejected(tmp_path: Path, name: str) -> None:
    content = build_zip([(name, b"unsafe")])
    if "\\" in name:
        content = content.replace(name.replace("\\", "/").encode(), name.encode())
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        inventory(path, content)


@pytest.mark.parametrize(
    "names",
    [
        ["same.py", "tame.py"],
        ["cafe\u0301.py", "caf\u00e9.py"],
        ["Folder/a.py", "folder/b.py"],
        ["module", "module/main.py"],
    ],
)
def test_duplicate_normalized_or_conflicting_paths_are_rejected(
    tmp_path: Path,
    names: list[str],
) -> None:
    content = build_zip([(name, b"content") for name in names])
    if names == ["same.py", "tame.py"]:
        content = content.replace(b"tame.py", b"same.py")
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        inventory(path, content)


class RawName(ZipInfo):
    """A member whose name is written as given bytes, as archivers other than Python do."""

    raw: bytes = b""
    flagged = False

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:  # noqa: N802
        return self.raw, self.flag_bits | (0x800 if self.flagged else 0)


def raw_member(raw: bytes, *, flagged: bool = False, unicode_path: bytes | None = None) -> RawName:
    member = RawName("placeholder.txt")
    member.raw, member.flagged = raw, flagged
    if unicode_path is not None:
        member.extra = struct.pack("<HH", 0x7075, len(unicode_path)) + unicode_path
    return member


def unicode_path_field(raw: bytes, name: str) -> bytes:
    return struct.pack("<BL", 1, zlib.crc32(raw)) + name.encode()


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (raw_member("café.txt".encode()), "café.txt"),
        (raw_member("café.txt".encode(), flagged=True), "café.txt"),
        (raw_member("日本/写真 😀.txt".encode()), "日本/写真 😀.txt"),
        (raw_member("cafe\u0301.txt".encode()), "café.txt"),
        (raw_member("café.txt".encode("cp437")), "café.txt"),
        (
            raw_member(b"caf_.txt", unicode_path=unicode_path_field(b"caf_.txt", "café.txt")),
            "café.txt",
        ),
        # The field belongs to another name, so a tool renamed the member and did not update it.
        (
            raw_member(b"renamed.txt", unicode_path=unicode_path_field(b"caf_.txt", "café.txt")),
            "renamed.txt",
        ),
    ],
)
def test_unicode_member_names_survive_every_way_to_write_them(
    tmp_path: Path, member: RawName, expected: str
) -> None:
    content = build_zip([(member, b"content")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    assert [entry.path for entry in inventory(path, content).entries] == [expected]


@pytest.mark.parametrize(
    "member",
    [
        raw_member(b"\xff.txt", flagged=True),
        raw_member(b"safe.txt", unicode_path=unicode_path_field(b"safe.txt", "../escape.txt")),
        raw_member(b"safe.txt", unicode_path=unicode_path_field(b"safe.txt", "a\x00.txt")),
        raw_member(
            b"safe.txt", unicode_path=struct.pack("<BL", 1, zlib.crc32(b"safe.txt")) + b"\xff"
        ),
    ],
)
def test_a_decoded_member_name_passes_the_same_path_rules(tmp_path: Path, member: RawName) -> None:
    content = build_zip([(member, b"content")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        inventory(path, content)


def test_symbolic_link_entry_is_rejected(tmp_path: Path) -> None:
    link = ZipInfo("source-link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    content = build_zip([(link, b"target.py")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        inventory(path, content)


def test_non_supported_compression_method_is_rejected(tmp_path: Path) -> None:
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_BZIP2) as archive:
        archive.writestr("main.py", b"print('no')")
    content = output.getvalue()
    path = tmp_path / "project.zip"
    path.write_bytes(content)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        inventory(path, content)


def test_archive_entry_and_uncompressed_limits_are_enforced(tmp_path: Path) -> None:
    content = build_zip([("large.py", b"0123456789")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)
    settings = get_settings().model_copy(
        update={
            "project_inventory_max_file_bytes": 5,
            "project_inventory_max_archive_uncompressed_bytes": 100,
        }
    )

    with pytest.raises(ProjectInventoryLimitError) as error:
        inventory(path, content, settings=settings)
    assert error.value.limit == "file"

    settings = settings.model_copy(
        update={
            "project_inventory_max_file_bytes": 20,
            "project_inventory_max_archive_uncompressed_bytes": 5,
        }
    )
    with pytest.raises(ProjectInventoryLimitError) as error:
        inventory(path, content, settings=settings)
    assert error.value.limit == "uncompressed"


def test_entry_count_and_nesting_limits_are_enforced(tmp_path: Path) -> None:
    content = build_zip([("one.py", b"1"), ("two.py", b"2")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)
    settings = get_settings().model_copy(update={"project_inventory_max_files": 1})

    with pytest.raises(ProjectInventoryLimitError) as error:
        inventory(path, content, settings=settings)
    assert error.value.limit == "files"

    content = build_zip([("src/deep/main.py", b"1")])
    path.write_bytes(content)
    settings = get_settings().model_copy(update={"project_inventory_max_nesting_depth": 2})
    with pytest.raises(ProjectInventoryLimitError) as error:
        inventory(path, content, settings=settings)
    assert error.value.limit == "nesting"


def test_compressed_size_and_registered_source_provenance_are_enforced(tmp_path: Path) -> None:
    content = build_zip([("main.py", b"content")])
    path = tmp_path / "project.zip"
    path.write_bytes(content)
    settings = get_settings().model_copy(
        update={"project_inventory_max_archive_compressed_bytes": len(content) - 1}
    )
    with pytest.raises(ProjectInventoryLimitError) as error:
        inventory(path, content, settings=settings)
    assert error.value.limit == "compressed"

    with pytest.raises(ProjectInventoryIntegrityError):
        build_project_inventory(
            path,
            original_filename="project.zip",
            expected_size_bytes=len(content),
            expected_sha256="0" * 64,
            settings=get_settings(),
        )
