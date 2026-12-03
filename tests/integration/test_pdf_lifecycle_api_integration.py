from collections.abc import AsyncGenerator
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def build_pdf() -> bytes:
    """Create a valid one-page PDF with extractable text and metadata."""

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
            "/Title": "PDF Lifecycle API Integration",
            "/Author": "ForgeStruct",
            "/Subject": "Complete PDF lifecycle",
            "/Creator": "ForgeStruct integration test",
            "/Producer": "pypdf",
        }
    )

    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def create_worker_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    """Create sessions on the integration test connection."""

    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


@pytest.mark.asyncio
async def test_pdf_upload_registration_and_extraction_api_lifecycle(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise upload, registration, storage, and PDF extraction through the API."""

    settings = get_settings().model_copy(
        update={
            "staging_local_path": str(tmp_path / "staging"),
            "storage_local_path": str(tmp_path / "storage"),
            "max_upload_size_bytes": 1024 * 1024,
            "registration_worker_lease_renewal_seconds": 3600,
        }
    )

    staging = LocalDurableStaging(Path(settings.staging_local_path))
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    session_factory = create_worker_session_factory(db_session)

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_staging_backend] = lambda: staging

    # The PDF service resolves settings directly rather than through FastAPI.
    monkeypatch.setattr(
        "backend.app.services.pdf_asset_extraction.get_settings",
        lambda: settings,
    )

    try:
        workspace = Workspace(name=f"PDF Lifecycle Workspace {uuid4()}")
        project = Project(
            workspace=workspace,
            name=f"PDF Lifecycle Project {uuid4()}",
        )
        db_session.add(project)
        await db_session.flush()
        await db_session.commit()

        transport = ASGITransport(app=app)

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            pdf_content = build_pdf()

            # 1. Upload a real PDF through the public API.
            upload_response = await client.post(
                f"/projects/{project.id}/files",
                files={
                    "upload": (
                        "document.pdf",
                        pdf_content,
                        "application/pdf",
                    )
                },
                headers={"Idempotency-Key": f"pdf-lifecycle-{uuid4()}"},
            )

            assert upload_response.status_code == 202
            upload_data = upload_response.json()
            operation_id = upload_data["id"]

            assert upload_data["status"] == "pending"
            assert upload_data["original_filename"] == "document.pdf"
            assert upload_data["size_bytes"] == len(pdf_content)

            # 2. Verify that registration is initially pending.
            pending_response = await client.get(
                f"/projects/{project.id}/file-registrations/{operation_id}"
            )

            assert pending_response.status_code == 200
            assert pending_response.json()["status"] == "pending"

            # 3. Process the actual staged upload with the real worker.
            worker = FileRegistrationWorker(
                session_factory=session_factory,
                staging=staging,
                storage=storage,
                settings=settings,
                worker_id=f"pdf-lifecycle-worker-{uuid4()}",
            )

            worker_result = await worker.run_once()

            assert worker_result.operation_id == UUID(operation_id)
            assert worker_result.outcome == RegistrationWorkerOutcome.COMPLETED

            # 4. Verify registration completion.
            completed_response = await client.get(
                f"/projects/{project.id}/file-registrations/{operation_id}"
            )

            assert completed_response.status_code == 200
            assert completed_response.json()["status"] == "completed"

            asset = await db_session.scalar(
                select(FileAsset).where(
                    FileAsset.registration_operation_id
                    == worker_result.operation_id
                )
            )

            assert asset is not None
            assert asset.status == FileAssetStatus.AVAILABLE

            # 5. Retrieve the registered file through the API.
            asset_response = await client.get(f"/files/{asset.id}")

            assert asset_response.status_code == 200
            asset_data = asset_response.json()

            assert asset_data["id"] == str(asset.id)
            assert asset_data["project_id"] == str(project.id)
            assert asset_data["original_filename"] == "document.pdf"
            assert asset_data["size_bytes"] == len(pdf_content)
            assert asset_data["status"] == "available"

            # Internal storage details must never leak through this endpoint.
            assert "storage_key" not in asset_data
            assert "storage_backend" not in asset_data

            # 6. Trigger real PDF extraction through the API.
            extraction_response = await client.post(
                f"/files/{asset.id}/pdf-extraction"
            )

            assert extraction_response.status_code == 201
            extraction_data = extraction_response.json()

            assert extraction_data["file_asset_id"] == str(asset.id)
            assert extraction_data["title"] == "PDF Lifecycle API Integration"
            assert extraction_data["author"] == "ForgeStruct"
            assert extraction_data["subject"] == "Complete PDF lifecycle"
            assert extraction_data["creator"] == "ForgeStruct integration test"
            assert extraction_data["producer"] == "pypdf"
            assert extraction_data["page_count"] == 1
            assert extraction_data["pages"] == [
                {
                    "page_number": 1,
                    "text": "Real PDF integration text.",
                }
            ]

            # 7. Retrieve the persisted extraction independently.
            retrieval_response = await client.get(
                f"/files/{asset.id}/pdf-extraction"
            )

            assert retrieval_response.status_code == 200
            retrieval_data = retrieval_response.json()

            assert retrieval_data == extraction_data

    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_staging_backend, None)