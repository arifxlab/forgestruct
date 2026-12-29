import bz2
import io
import json
import struct
import tarfile
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from backend.app.services.file_classification import classify_file


def package(*names: str, mimetype: str | None = None) -> bytes:
    content = io.BytesIO()
    with ZipFile(content, "w", ZIP_STORED) as archive:
        if mimetype is not None:
            archive.writestr("mimetype", mimetype)
        for name in names:
            archive.writestr(name, "<xml/>")
    return content.getvalue()


def package_with(content: bytes) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_STORED) as archive:
        archive.writestr("report.pdf", content)
    return output.getvalue()


def tar_with(content: bytes) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo("report.pdf")
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    return output.getvalue()


PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\nstartxref\n0\n%%EOF\n"
PE = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + bytes(100)
ODS = package("content.xml", mimetype="application/vnd.oasis.opendocument.spreadsheet")
PPTX = package("[Content_Types].xml", "ppt/presentation.xml")


@pytest.mark.parametrize(
    ("name", "content", "file_format", "category", "mismatch"),
    [
        ("a.pdf", b"%PDF-1.7\nbody", "pdf", "document", False),
        ("a.txt", b"%PDF-1.7\nbody", "pdf", "document", True),
        ("invoice.pdf", PE, "exe", "executable", True),
        ("invoice", PE, "exe", "executable", False),
        ("a.zip", package("a.txt"), "zip", "archive", False),
        ("a.docx", package("a.txt"), "zip", "archive", True),
        ("a.ods", ODS, "ods", "spreadsheet", False),
        ("a.pptx", PPTX, "pptx", "presentation", False),
        ("a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "ole", "document", False),
        ("a.png", b"\x89PNG\r\n\x1a\n" + bytes(40), "png", "image", False),
        ("a.webp", b"RIFF\x10\0\0\0WEBP" + bytes(40), "webp", "image", False),
        ("a.gz", b"\x1f\x8b\x08" + bytes(40), "gzip", "archive", False),
        ("a.csv", b"name,size\na,1\nb,2\n", "csv", "data", False),
        ("a.csv", b"no table here", "txt", "text", False),
        ("a.txt", b"Dear Sir, Madam\nyes, no\n", "txt", "text", False),
        ("a.md", b"# Title\n", "txt", "text", False),
        ("a.json", json.dumps({"a": [1]}).encode(), "json", "data", False),
        ("a.json", b"{not json", "txt", "text", True),
        ("a.json", b"[" * 100_000, "txt", "text", True),
        ("a.xml", b"<?xml version='1.0'?><a/>", "xml", "data", False),
        ("a.html", b"<!DOCTYPE html><p>hi", "html", "text", False),
        ("a.txt", "Größe".encode("utf-16"), "txt", "text", False),
        ("a.bin", bytes(range(256)) * 4, "unknown", "unknown", False),
        ("a.txt", b"", "empty", "unknown", False),
        ("a.pdf", b"", "empty", "unknown", True),
        ("a.txt", b"MZ is how this sentence starts.", "txt", "text", False),
        ("a.txt", b"BMW builds cars, and this is text.", "txt", "text", False),
        ("a.txt", b"MZ is how this long text starts. " * 9, "txt", "text", False),
        ("a.txt", b"BZhang wrote this letter.", "txt", "text", False),
        ("a.txt", b"The ftyp box starts an MP4 file.", "txt", "text", False),
        ("a.txt", b"a" * 257 + b"ustar", "txt", "text", False),
        ("a.rtf", b"{\\rtf1 text}", "rtf", "document", False),
        ("a.jpg", b"\xff\xd8\xff\xe0" + bytes(40), "jpeg", "image", False),
        ("a.gif", b"GIF89a" + bytes(40), "gif", "image", False),
        ("a.gif", b"\xff\xd8\xff\xe0" + bytes(40), "jpeg", "image", True),
        ("a.mp4", b"\0\0\0\x18ftypisom" + bytes(40), "mp4", "audio_video", False),
        ("a.heic", b"\0\0\0\x18ftypheic" + bytes(40), "unknown", "unknown", False),
        ("a.mp4", b"\0\0\0\x18ftypavif" + bytes(40), "unknown", "unknown", True),
        ("a.bz2", bz2.compress(b"text"), "bzip2", "archive", False),
        ("a.bz2", bz2.compress(b""), "bzip2", "archive", False),
        ("a.tar", tar_with(PDF), "tar", "archive", False),
        ("a.pdf", tar_with(PDF), "tar", "archive", True),
        ("a.zip", package_with(PDF), "zip", "archive", False),
        ("a.pdf", PE + PDF, "exe", "executable", True),
        ("a.pdf", b"\x7fELF" + bytes(60) + PDF, "elf", "executable", True),
        ("a.pdf", b"\r\n" + PDF, "pdf", "document", False),
    ],
)
def test_format_comes_from_the_content(
    tmp_path: Path, name: str, content: bytes, file_format: str, category: str, mismatch: bool
) -> None:
    path = tmp_path / "content"
    path.write_bytes(content)
    suffix = Path(name).suffix or None
    result = classify_file(path, extension=suffix)
    assert (result.file_format, result.category, result.extension_mismatch) == (
        file_format,
        category,
        mismatch,
    )


def test_truncated_archives_are_classified_without_an_error(tmp_path: Path) -> None:
    for content in (package("a.txt")[:40], PPTX[:-10], b"PK\x03\x04", b"MZ", b"RIFF"):
        path = tmp_path / "content"
        path.write_bytes(content)
        assert classify_file(path, extension=".zip").file_format
