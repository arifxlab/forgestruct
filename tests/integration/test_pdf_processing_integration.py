import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import backend.app.models.file_registration_operation  # noqa: F401
import pytest
from backend.app.core.config import get_settings
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration import register_staged_file
from backend.app.services.file_staging import StagedFile
from backend.app.services.pdf_processing import process_file_asset_pdf
from backend.app.storage.local import LocalStorageBackend
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload


def build_pdf() -> bytes:
    """Create a valid one-page PDF containing extractable text and metadata."""

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    )
                }
            )
        }
    )

    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 72 720 Td (Real PDF integration text.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.add_metadata(
        {
            "/Title": "PDF Processing Integration",
            "/Author": "ForgeStruct",
            "/Subject": "End-to-end PDF processing",
            "/Creator": "ForgeStruct integration test",
            "/Producer": "pypdf",
        }
    )

    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.asyncio
async def test_process_file_asset_pdf_extracts_and_persists_pdf(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    pdf_content = build_pdf()
    staged_path = tmp_path / "document.pdf"
    staged_path.write_bytes(pdf_content)
    staged_file = StagedFile(
        path=staged_path,
        size_bytes=len(pdf_content),
        sha256=hashlib.sha256(pdf_content).hexdigest(),
    )

    workspace = Workspace(name=f"PDF Processing Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name="PDF Processing Integration Project",
    )
    db_session.add(project)
    await db_session.flush()
    await db_session.commit()

    storage_root = tmp_path / "storage"
    storage = LocalStorageBackend(storage_root)
    settings = get_settings().model_copy(
        update={"storage_local_path": str(storage_root)}
    )
    asset = await register_staged_file(
        db_session,
        storage,
        staged_file,
        project_id=project.id,
        original_filename="document.pdf",
        storage_backend="local",
        declared_media_type="application/pdf",
    )

    extraction = await process_file_asset_pdf(db_session, asset.id, settings)
    persisted_extraction = await db_session.scalar(
        select(PdfExtraction)
        .options(selectinload(PdfExtraction.pages))
        .where(PdfExtraction.file_asset_id == asset.id)
    )

    assert persisted_extraction is not None
    assert persisted_extraction.id == extraction.id
    assert persisted_extraction.file_asset_id == asset.id
    assert persisted_extraction.title == "PDF Processing Integration"
    assert persisted_extraction.author == "ForgeStruct"
    assert persisted_extraction.subject == "End-to-end PDF processing"
    assert persisted_extraction.creator == "ForgeStruct integration test"
    assert persisted_extraction.producer == "pypdf"
    assert persisted_extraction.page_count == 1
    assert [(page.page_number, page.text) for page in persisted_extraction.pages] == [
        (1, "Real PDF integration text.")
    ]