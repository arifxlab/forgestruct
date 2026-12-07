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
