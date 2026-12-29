import random
import re
import struct
import tarfile
from io import BytesIO, FileIO
from itertools import product
from pathlib import Path
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZIP_LZMA, ZIP_STORED, ZipFile

import pytest
from backend.app.core.config import get_settings
from backend.app.services.file_format_detection import (
    DetectedFileFormat,
    FileDetectionError,
    detect_file_format,
)
from docx import Document
from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\nstartxref\n0\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n"


def build_docx() -> bytes:
    document = Document()
    document.add_paragraph("DOCX content")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_detects_docx_from_package_contents_not_filename_or_extension(tmp_path: Path) -> None:
    path = tmp_path / "not-a-word-file.bin"
    path.write_bytes(build_docx())

    detection = detect_file_format(path)

    assert detection.file_format == DetectedFileFormat.DOCX
    assert detection.media_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )


def test_arbitrary_zip_remains_zip(tmp_path: Path) -> None:
    path = tmp_path / "archive.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("notes.txt", "not an Office document")

    detection = detect_file_format(path)

    assert detection.file_format == DetectedFileFormat.ZIP
    assert detection.media_type == "application/zip"


def test_zip_with_docx_named_parts_but_wrong_content_type_remains_zip(tmp_path: Path) -> None:
    path = tmp_path / "misleading.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types><Override PartName="/word/document.xml" ContentType="text/plain" /></Types>',
        )
        archive.writestr("word/document.xml", "not a Word document")

    detection = detect_file_format(path)

    assert detection.file_format == DetectedFileFormat.ZIP
    assert detection.media_type == "application/zip"


def test_detects_utf8_and_bom_marked_utf16_text_by_content(tmp_path: Path) -> None:
    utf8_path = tmp_path / "document.bin"
    utf8_path.write_bytes("Plain text\nwith Unicode: café".encode())
    utf16_path = tmp_path / "another.bin"
    utf16_path.write_bytes(b"\xff\xfe" + "Text in UTF-16".encode("utf-16-le"))

    utf8_detection = detect_file_format(utf8_path)
    utf16_detection = detect_file_format(utf16_path)

    assert utf8_detection.file_format == DetectedFileFormat.TXT
    assert utf8_detection.media_type == "text/plain"
    assert utf16_detection.file_format == DetectedFileFormat.TXT
    assert utf16_detection.media_type == "text/plain"


def test_empty_and_binary_files_are_not_misidentified_as_text(tmp_path: Path) -> None:
    empty_path = tmp_path / "empty.txt"
    empty_path.write_bytes(b"")
    binary_path = tmp_path / "binary.txt"
    binary_path.write_bytes(b"\x00\x01\x02\xff")
    invisible_control_path = tmp_path / "invisible-control.txt"
    invisible_control_path.write_bytes("hidden\u200btext".encode())

    assert detect_file_format(empty_path).file_format == DetectedFileFormat.UNKNOWN
    assert detect_file_format(binary_path).file_format == DetectedFileFormat.UNKNOWN
    assert detect_file_format(invisible_control_path).file_format == DetectedFileFormat.UNKNOWN


def build_xlsx() -> bytes:
    output = BytesIO()
    workbook = Workbook()
    workbook.create_sheet("Data")
    workbook.save(output)
    return output.getvalue()


def build_zip(name: str, content: bytes, compression: int = ZIP_STORED) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", compression) as archive:
        archive.writestr(name, content)
    return output.getvalue()


def build_tar(name: str, content: bytes) -> bytes:
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(content)
        archive.addfile(member, BytesIO(content))
    return output.getvalue()


def damage_member(package: bytes, name: str) -> bytes:
    """Overwrite the compressed bytes of one member and leave the archive structure intact."""

    with ZipFile(BytesIO(package)) as archive:
        member = archive.getinfo(name)
    name_size, extra_size = struct.unpack_from("<HH", package, member.header_offset + 26)
    start = member.header_offset + 30 + name_size + extra_size
    length = min(20, member.compress_size)
    return package[:start] + b"\xff" * length + package[start + length :]


def detect(tmp_path: Path, content: bytes) -> tuple[str, str | None]:
    path = tmp_path / "content"
    path.write_bytes(content)
    detection = detect_file_format(path)
    return detection.file_format.value, detection.media_type


@pytest.mark.parametrize(
    ("content", "file_format", "media_type"),
    [
        (PDF, "pdf", "application/pdf"),
        (build_zip("a.txt", b"text"), "zip", "application/zip"),
        (b"PK\x05\x06" + bytes(18), "zip", "application/zip"),
        (PNG + bytes(20), "png", "image/png"),
        (b"\xff\xd8\xff\xe0\x00\x10JFIF", "jpeg", "image/jpeg"),
        (b"\xff\xd8\xff\xe1\x00\x10Exif", "jpeg", "image/jpeg"),
        (b"GIF87a" + bytes(20), "gif", "image/gif"),
        (b"GIF89a" + bytes(20), "gif", "image/gif"),
        (bytes(range(256)), "unknown", None),
        (b"", "unknown", None),
    ],
)
def test_each_format_is_identified_by_its_signature(
    tmp_path: Path, content: bytes, file_format: str, media_type: str | None
) -> None:
    assert detect(tmp_path, content) == (file_format, media_type)


@pytest.mark.parametrize(
    ("content", "file_format"),
    [
        (PNG[:-1], "unknown"),
        (PNG[1:] + bytes(20), "unknown"),
        (b"\xff\xd8", "unknown"),
        (b"GIF88a" + bytes(20), "unknown"),
        (b"%PDF", "txt"),
        (b"PK", "txt"),
        (b"\x00" + PNG, "unknown"),
        (b"\x00GIF89a", "unknown"),
    ],
)
def test_partial_wrong_or_displaced_signatures_are_not_matched(
    tmp_path: Path, content: bytes, file_format: str
) -> None:
    assert detect(tmp_path, content)[0] == file_format


@pytest.mark.parametrize(
    ("content", "file_format"),
    [
        (build_zip("report.pdf", PDF), "zip"),
        (build_tar("report.pdf", PDF), "unknown"),
        (PNG + b"\x00\x00\x00\x10tEXt" + PDF, "png"),
        (b"\xff\xd8\xff\xfe\x00\x40" + PDF, "jpeg"),
        (b"GIF89a" + bytes(8) + PDF, "gif"),
        (b"\x7fELF" + bytes(60) + PDF, "unknown"),
        (b"MZ" + bytes(58) + struct.pack("<I", 200) + PDF.ljust(136) + b"PE\0\0" + PDF, "unknown"),
        (b"A PDF file starts with %PDF-1.7 and a line break.\n", "txt"),
        (b"<!doctype html><p>The %PDF- marker</p>", "txt"),
    ],
)
def test_pdf_marker_inside_another_format_does_not_make_it_a_pdf(
    tmp_path: Path, content: bytes, file_format: str
) -> None:
    assert detect(tmp_path, content)[0] == file_format


@pytest.mark.parametrize("prefix", [b"\r\n\r\n", b"\xef\xbb\xbf", b"\x00junk\xff\n", b"x" * 1000])
def test_complete_pdf_after_leading_junk_is_still_a_pdf(tmp_path: Path, prefix: bytes) -> None:
    assert detect(tmp_path, prefix + PDF)[0] == "pdf"


def build_pdf() -> bytes:
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize("offset", [0, 1, 1016, 1017, 1019, 1020, 1023])
def test_real_pdf_may_start_anywhere_in_the_first_kilobyte(tmp_path: Path, offset: int) -> None:
    pdf = build_pdf()
    assert pdf.startswith(b"%PDF-1.3")
    assert detect(tmp_path, b"x" * offset + pdf) == ("pdf", "application/pdf")


@pytest.mark.parametrize("offset", [1024, 1025, 2000])
def test_real_pdf_that_starts_after_the_first_kilobyte_is_not_a_pdf(
    tmp_path: Path, offset: int
) -> None:
    assert detect(tmp_path, b"x" * offset + build_pdf())[0] == "txt"


@pytest.mark.parametrize(
    "header",
    [
        b"%PDF-1.4 %\xe2\xe3\xcf\xd3\r\n",
        b"%PDF-1.4\r%\xe2\xe3\xcf\xd3\r",
        b"%PDF-2.0\n%\xe2\xe3\xcf\xd3\n% made by a tool\n\n",
    ],
)
def test_comments_before_the_first_object_are_allowed(tmp_path: Path, header: bytes) -> None:
    pdf = b"\nmentions %PDF-1.7 first\n" + header + PDF.split(b"\n", 1)[1]
    assert detect(tmp_path, pdf)[0] == "pdf"


@pytest.mark.parametrize(
    "content",
    [
        b"Quoted prose: %PDF-1.7 means header; %%EOF means end.\n",
        b"The first line is\n%PDF-1.7\nand the last line is\n%%EOF\n",
        b"Header:\n%PDF-1.7\n1 0 obj starts an object.\nstartxref\n0\n%%EOF ends it.\n",
        b"Header: %PDF-1.7 or later\n1 0 obj\n<<>>\nendobj\nstartxref\n0\n%%EOF\n",
        b"Body:\n%PDF-1.7\n1 0 obj\n<<>>\nendobj\nwithout an end\n",
        b"End:\n%PDF-1.7\n1 0 obj\n<<>>\nendobj\nstartxref is followed by %%EOF\n",
        b"Repeated: " + b"%PDF-1.7\n%" * 200 + b"\nstartxref\n0\n%%EOF\n",
        b"Digits:\n%PDF-1.7\n" + b"1 " * 3000 + b"\nstartxref\n0\n%%EOF\n",
    ],
)
def test_text_about_pdf_files_is_text(tmp_path: Path, content: bytes) -> None:
    assert detect(tmp_path, content) == ("txt", "text/plain")


def insert_before_first_object(pdf: bytes, inserted: bytes) -> bytes:
    """Insert bytes and correct every stored position, so that the PDF stays valid."""

    first = pdf.index(b"1 0 obj")
    body, table = pdf[:first] + inserted + pdf[first:], pdf.rindex(b"\nxref") + len(inserted)
    entries = re.sub(
        rb"(\d{10})( \d{5} n)",
        lambda match: b"%010d" % (int(match[1]) + len(inserted)) + match[2],
        body[table:],
    )
    return body[:table] + re.sub(
        rb"(?<=startxref\n)\d+", lambda match: b"%d" % (int(match[0]) + len(inserted)), entries
    )


def test_pdf_with_a_long_comment_before_its_first_object_is_a_pdf(tmp_path: Path) -> None:
    pdf = insert_before_first_object(build_pdf(), b"%" + b"c" * 5000 + b"\n")
    content = b"leading junk\n" + pdf
    assert (content.index(b"%PDF-"), content.index(b"1 0 obj")) == (13, 5030)
    assert len(PdfReader(BytesIO(content), strict=False).pages) == 1
    assert detect(tmp_path, content) == ("pdf", "application/pdf")


@pytest.mark.parametrize("offset", [1, 13, 1023])
@pytest.mark.parametrize(
    "inserted",
    [
        b"%" + b"c" * 3000 + b"\n",
        b"%" + b"c" * 4096 + b"\r\n",
        b"%" + b"\xe2\x00" * 500_000 + b"\n",
        b"% a short comment\n" * 10_000,
        b"\n" * 10_000,
    ],
    ids=["short", "sample", "megabyte", "lines", "blank"],
)
def test_nothing_before_the_first_object_is_too_long(
    tmp_path: Path, offset: int, inserted: bytes
) -> None:
    pdf = insert_before_first_object(build_pdf(), inserted)
    assert len(PdfReader(BytesIO(pdf)).pages) == 1
    assert detect(tmp_path, b"x" * offset + pdf)[0] == "pdf"


def test_long_comment_does_not_extend_the_search_for_the_header(tmp_path: Path) -> None:
    pdf = insert_before_first_object(build_pdf(), b"%" + b"c" * 5000 + b"\n")
    assert detect(tmp_path, b"x" * 1024 + pdf)[0] == "txt"


def test_positions_may_already_count_the_leading_junk(tmp_path: Path) -> None:
    junk = b"x" * 99 + b"\n"
    pdf = insert_before_first_object(build_pdf(), b"%" + b"c" * 5000 + b"\n")
    position = int(pdf[pdf.rindex(b"startxref\n") + 10 :].split()[0])
    counted = pdf.replace(b"startxref\n%d" % position, b"startxref\n%d" % (position + 100))
    assert detect(tmp_path, junk + counted)[0] == "pdf"


def test_objects_and_end_may_contain_comments(tmp_path: Path) -> None:
    pdf = (
        b"%PDF-1.7\n1 % number\n0 obj % object\n<<>>\nendobj\n"
        b"startxref\n0 % position\n% made by a tool\n%%EOF\n"
    )
    assert detect(tmp_path, b"junk\n" + pdf)[0] == "pdf"


@pytest.mark.parametrize(
    "position", [b"0", b"5", b"6000", b"999999", b"9" * 30, b"9" * 900, b"-1", b"x", b""]
)
def test_marker_with_a_wrong_position_and_no_object_is_not_a_pdf(
    tmp_path: Path, position: bytes
) -> None:
    content = b"About:\n%PDF-1.7\n%" + b"c" * 5000 + b"\nstartxref\n" + position + b"\n%%EOF\n"
    assert detect(tmp_path, content)[0] == "txt"


def junk_pdf_with_first_object_at(offset: int, *, junk: bytes = b"leading junk\n") -> bytes:
    pdf = build_pdf()
    comment = offset - len(junk) - pdf.index(b"1 0 obj") - 2
    content = junk + insert_before_first_object(pdf, b"%" + b"c" * comment + b"\n")
    assert content.index(b"1 0 obj") == offset
    return content


def with_wrong_position(content: bytes) -> bytes:
    return re.sub(rb"(?<=startxref\n)\d+", b"999999", content)


def test_wrong_position_and_first_object_that_crosses_4_kib_is_a_pdf(tmp_path: Path) -> None:
    content = junk_pdf_with_first_object_at(4088)
    assert (content.index(b"%PDF-"), content.index(b"<<")) == (13, 4096)
    assert len(PdfReader(BytesIO(content), strict=False).pages) == 1
    assert detect(tmp_path, content) == ("pdf", "application/pdf")
    assert detect(tmp_path, with_wrong_position(content)) == ("pdf", "application/pdf")


@pytest.mark.parametrize("junk", [b"x", b"leading junk\n", b"x" * 1023])
def test_wrong_position_needs_an_object_that_starts_in_the_first_4_kib(
    tmp_path: Path, junk: bytes
) -> None:
    for offset in range(4080, 4112):
        content = junk_pdf_with_first_object_at(offset, junk=junk)
        assert detect(tmp_path, content)[0] == "pdf"
        detected = detect(tmp_path, with_wrong_position(content))[0]
        assert (detected == "pdf") == (offset < 4096), offset


@pytest.mark.parametrize(
    "opening",
    [
        (b"1", b"0 obj<"),
        (b"1 0", b"obj<"),
        (b"1 0 obj", b"<"),
        (b"1 0 obj", b"true"),
        (b"1 0 obj", b"5"),
    ],
)
def test_wrong_position_needs_an_opening_that_ends_in_the_first_5_kib(
    tmp_path: Path, opening: tuple[bytes, bytes]
) -> None:
    def content(start: int, filler: bytes, end: int) -> bytes:
        gap = end - start - len(opening[0]) - len(opening[1])
        spread = b"%" + b"c" * (gap - 2) + b"\n" if filler == b"%" else filler * gap
        head = b"\xff\n%PDF-1.7\n".ljust(start, b"\n") + opening[0] + spread + opening[1]
        assert len(head) == end
        return head + b"\nendobj\nstartxref\n999999\n%%EOF\n"

    for case in product((100, 4088, 4095), (b" ", b"\0", b"\n", b"%")):
        assert detect(tmp_path, content(*case, 5120))[0] == "pdf", case
        assert detect(tmp_path, content(*case, 5121))[0] == "unknown", case


@pytest.mark.parametrize("header", [1, 1023])
@pytest.mark.parametrize("target", [b"xref\n0", b"xref %c\n0", b"4 0 obj", b"4 %c\n0 obj"])
def test_position_must_lead_to_cross_references_in_the_2_kib_read_there(
    tmp_path: Path, target: bytes, header: int
) -> None:
    def content(distance: int) -> bytes:
        body = b"%PDF-1.7\n%" + b"c" * 6000 + b"\n"
        end = b"\nstartxref\n%d\n%%%%EOF\n" % len(body)
        return b"\xff" * header + body + b" " * (distance - len(target)) + target + end

    # The read starts at the stored number, and the position itself is behind the header.
    assert detect(tmp_path, content(2048 - header))[0] == "pdf"
    assert detect(tmp_path, content(2049 - header))[0] == "unknown"


def test_end_must_be_complete_in_the_last_kilobyte(tmp_path: Path) -> None:
    pdf = b"\xff\n%PDF-1.7\n1 0 obj\n<<>>\nendobj\n" + b"\n" * 2000
    end = b"startxref\n0\n%%EOF"
    assert detect(tmp_path, pdf + end.ljust(1024, b"\n"))[0] == "pdf"
    assert detect(tmp_path, pdf + end.ljust(1025, b"\n"))[0] == "unknown"


def test_wrong_position_needs_the_version_alone_on_its_line(tmp_path: Path) -> None:
    pdf = b"junk\n%PDF-1.7 % made by a tool\n1 0 obj\n<<>>\nendobj\nstartxref\n999999\n%%EOF\n"
    assert detect(tmp_path, pdf)[0] == "pdf"
    assert detect(tmp_path, pdf.replace(b"% made", b"made"))[0] == "txt"


def record_reads(path: Path, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    requested: list[int] = []
    original_open = Path.open

    class RecordingFile(FileIO):
        def read(self, size: int | None = -1, /) -> bytes:
            requested.append(-1 if size is None else size)
            return super().read(size)

    def recording_open(target: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        return RecordingFile(target, "r") if target == path else original_open(target, mode)

    monkeypatch.setattr(Path, "open", recording_open)
    return requested


def test_searching_for_a_displaced_pdf_reads_a_bounded_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "content"
    path.write_bytes(b"junk\n%PDF-1.7\n%" + b"x" * (8 * 1024 * 1024) + PDF)
    requested: list[int] = []
    original_open = Path.open

    class RecordingFile(FileIO):
        def read(self, size: int | None = -1, /) -> bytes:
            requested.append(-1 if size is None else size)
            return super().read(size)

    def recording_open(target: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        return RecordingFile(target, "r") if target == path else original_open(target, mode)

    monkeypatch.setattr(Path, "open", recording_open)
    assert detect_file_format(path).file_format == "txt"
    assert min(requested) > 0
    assert sum(requested) <= 8 * 1024


def test_following_the_stored_position_reads_a_bounded_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "content"
    comment = b"%" + b"c" * (8 * 1024 * 1024) + b"\n"
    path.write_bytes(b"junk\n" + insert_before_first_object(build_pdf(), comment))
    requested = record_reads(path, monkeypatch)
    assert detect_file_format(path).file_format == "pdf"
    assert min(requested) > 0
    assert sum(requested) <= 8 * 1024


@pytest.mark.parametrize("size", [0, 8 * 1024 * 1024])
def test_wrong_position_reads_a_bounded_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    path = tmp_path / "content"
    head, tail = junk_pdf_with_first_object_at(4088).split(b"\nxref", 1)
    path.write_bytes(with_wrong_position(head + b"\n" * size + b"\nxref" + tail))
    requested = record_reads(path, monkeypatch)
    assert detect_file_format(path).file_format == "pdf"
    assert min(requested) > 0
    assert sum(requested) <= 8 * 1024


def test_pdf_marker_is_searched_only_in_the_first_kilobyte(tmp_path: Path) -> None:
    assert detect(tmp_path, b"x" * 1024 + PDF)[0] == "txt"


@pytest.mark.parametrize("content", [b"\xc3", b"abc\xe2\x82", b"\xff\xfea"])
def test_text_that_ends_inside_a_character_is_not_text(tmp_path: Path, content: bytes) -> None:
    assert detect(tmp_path, content)[0] == "unknown"


@pytest.mark.parametrize("offset", [1022, 1023])
def test_character_split_by_the_sample_boundary_is_still_text(tmp_path: Path, offset: int) -> None:
    assert detect(tmp_path, b"a" * offset + "€ and more".encode())[0] == "txt"


@pytest.mark.parametrize(
    "content",
    [
        damage_member(build_docx(), "[Content_Types].xml"),
        damage_member(build_xlsx(), "[Content_Types].xml"),
        damage_member(build_xlsx(), "_rels/.rels"),
        damage_member(build_xlsx(), "xl/workbook.xml"),
        damage_member(build_xlsx(), "xl/_rels/workbook.xml.rels"),
        *(
            build_zip(
                "[Content_Types].xml", f"<?xml version='1.0' encoding='{name}'?><a/>".encode()
            )
            for name in ("no-such-encoding", "rot13", "utf-7")
        ),
        build_zip("[Content_Types].xml", b"<!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>"),
        build_zip("[Content_Types].xml", b"<a>" * 50_000, ZIP_DEFLATED),
        damage_member(
            build_zip("[Content_Types].xml", b"<a/>" * 9, ZIP_LZMA), "[Content_Types].xml"
        ),
        damage_member(
            build_zip("[Content_Types].xml", b"<a/>" * 9, ZIP_BZIP2), "[Content_Types].xml"
        ),
        build_docx()[:-30],
        b"PK\x03\x04",
    ],
)
def test_damaged_or_hostile_package_is_reported_as_a_plain_zip(
    tmp_path: Path, content: bytes
) -> None:
    assert detect(tmp_path, content) == ("zip", "application/zip")


@pytest.mark.parametrize("compression", [ZIP_BZIP2, ZIP_LZMA])
def test_package_metadata_with_a_nonstandard_compression_is_not_opened(
    tmp_path: Path, compression: int
) -> None:
    output = BytesIO()
    with (
        ZipFile(BytesIO(build_docx())) as source,
        ZipFile(output, "w", compression) as target,
    ):
        for name in source.namelist():
            target.writestr(name, source.read(name))
    assert detect(tmp_path, output.getvalue())[0] == "zip"


@pytest.mark.parametrize(
    "original",
    [build_docx(), build_xlsx(), build_tar("a.pdf", PDF), b"\r\n" + PDF],
    ids=["docx", "xlsx", "tar", "pdf"],
)
def test_random_damage_never_raises_and_the_answer_is_repeatable(
    tmp_path: Path, original: bytes
) -> None:
    generator = random.Random(20261229)
    path = tmp_path / "content"
    settings = get_settings()
    for _ in range(150):
        content = bytearray(original)
        for _ in range(generator.choice((1, 3, 30))):
            content[generator.randrange(len(content))] = generator.randrange(256)
        path.write_bytes(content[: generator.randrange(1, len(content) + 1)])
        assert detect_file_format(path, settings=settings) == detect_file_format(
            path, settings=settings
        )


def test_unreadable_file_is_a_structured_error(tmp_path: Path) -> None:
    with pytest.raises(FileDetectionError):
        detect_file_format(tmp_path / "missing")
    with pytest.raises(FileDetectionError):
        detect_file_format(tmp_path)
