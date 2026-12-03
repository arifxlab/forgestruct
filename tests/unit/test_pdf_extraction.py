from io import BytesIO
from pathlib import Path

import pytest
from backend.app.services.file_format_detection import (
    DetectedFileFormat,
    detect_file_format,
)
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    UnsupportedDocumentFormatError,
    extract_pdf,
)
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)


def create_pdf(path: Path) -> None:
    """Generate a small real PDF containing extractable text."""

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    writer.add_metadata(
        {
            "/Title": "ForgeStruct Test Document",
            "/Author": "ForgeStruct",
            "/Subject": "PDF extraction test",
        }
    )

    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )

    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): font,
                }
            )
        }
    )

    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 72 720 Td (Hello ForgeStruct PDF) Tj ET")

    page[NameObject("/Contents")] = writer._add_object(content)

    output = BytesIO()
    writer.write(output)
    path.write_bytes(output.getvalue())


@pytest.mark.asyncio
async def test_extract_pdf_metadata_page_count_and_text(
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "document.pdf"
    create_pdf(pdf_path)

    result = await extract_pdf(pdf_path)

    assert result.page_count == 1
    assert result.metadata.title == "ForgeStruct Test Document"
    assert result.metadata.author == "ForgeStruct"
    assert result.metadata.subject == "PDF extraction test"
    assert len(result.pages) == 1
    assert result.pages[0].page_number == 1
    assert "Hello ForgeStruct PDF" in result.pages[0].text


@pytest.mark.asyncio
async def test_pdf_detection_ignores_filename_extension(
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "document.bin"
    create_pdf(pdf_path)

    detection = detect_file_format(pdf_path)

    assert detection.file_format == DetectedFileFormat.PDF
    assert detection.media_type == "application/pdf"


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_non_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "document.pdf"
    path.write_text("This is not a PDF.", encoding="utf-8")

    with pytest.raises(UnsupportedDocumentFormatError):
        await extract_pdf(path)


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_malformed_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "malformed.pdf"
    path.write_bytes(b"%PDF-1.7\nnot a valid PDF document")

    with pytest.raises(InvalidPdfError):
        await extract_pdf(path)


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_missing_file(
    tmp_path: Path,
) -> None:
    with pytest.raises(InvalidPdfError):
        await extract_pdf(tmp_path / "missing.pdf")


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_encrypted_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "encrypted.pdf"

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("test-password")

    output = BytesIO()
    writer.write(output)
    path.write_bytes(output.getvalue())

    with pytest.raises(EncryptedPdfError):
        await extract_pdf(path)
