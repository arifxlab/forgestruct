from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from backend.app.services.file_format_detection import DetectedFileFormat, detect_file_format
from docx import Document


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
