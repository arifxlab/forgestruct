import hashlib
from collections.abc import AsyncGenerator
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import (
    require_file_asset_reader,
    require_file_asset_writer,
    require_processing_operation_reader,
    require_project_reader,
    require_project_writer,
)
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileAssetStatus, ProcessingOperationStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
)
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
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
async def test_pdf_upload_registration_extraction_and_purge_api_lifecycle(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise upload through physical purge across the public API and real workers."""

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
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[require_project_reader] = lambda: None
    app.dependency_overrides[require_project_writer] = lambda: None
    app.dependency_overrides[require_processing_operation_reader] = lambda: None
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
                    FileAsset.registration_operation_id == worker_result.operation_id
                )
            )

            assert asset is not None
            assert asset.status == FileAssetStatus.AVAILABLE
            asset_id = asset.id
            storage_key = asset.storage_key
            assert storage_key is not None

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

            content_response = await client.get(f"/files/{asset.id}/content")
            assert content_response.status_code == 200
            assert content_response.content == pdf_content
            assert content_response.headers["content-type"] == "application/octet-stream"
            assert content_response.headers["x-content-type-options"] == "nosniff"
            assert content_response.headers["cache-control"] == "private, no-store"

            storage_path = Path(settings.storage_local_path) / asset.storage_key
            storage_path.write_bytes(b"x" * len(pdf_content))
            tampered_content_response = await client.get(f"/files/{asset.id}/content")
            assert tampered_content_response.status_code == 409

            storage_path.write_bytes(b"x" * (settings.max_upload_size_bytes + 1))
            oversized_content_response = await client.get(f"/files/{asset.id}/content")
            assert oversized_content_response.status_code == 409
            storage_path.write_bytes(pdf_content)

            # 6. Trigger real PDF extraction through the API.
            extraction_response = await client.post(f"/files/{asset.id}/pdf-extraction")

            assert extraction_response.status_code == 202
            extraction_operation = extraction_response.json()
            processing_operation_id = extraction_operation["id"]

            assert extraction_operation["file_asset_id"] == str(asset.id)
            assert extraction_operation["operation_type"] == "pdf_extraction"
            assert extraction_operation["status"] == "pending"
            assert extraction_operation["attempt_count"] == 0

            # 7. Execute the real worker against the same transaction-bound sessions.
            processing_worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"pdf-processing-worker-{uuid4()}",
            )

            processing_result = await processing_worker.run_once()

            assert processing_result is not None
            assert processing_result.operation_id == UUID(processing_operation_id)
            assert processing_result.outcome == ProcessingExecutionOutcome.COMPLETED

            # 8. Retrieve the completed processing operation through the API.
            operation_response = await client.get(
                f"/processing-operations/{processing_operation_id}"
            )

            assert operation_response.status_code == 200
            operation_data = operation_response.json()
            for internal_field in (
                "lease_owner",
                "lease_generation",
                "lease_expires_at",
                "next_attempt_at",
                "last_error",
            ):
                assert internal_field not in operation_data

            assert operation_data["id"] == processing_operation_id
            assert operation_data["file_asset_id"] == str(asset.id)
            assert operation_data["operation_type"] == "pdf_extraction"
            assert operation_data["status"] == "completed"
            assert operation_data["attempt_count"] == 1
            assert operation_data["last_error_code"] is None

            # 9. Retrieve and verify the persisted extraction result.
            retrieval_response = await client.get(f"/files/{asset.id}/pdf-extraction")

            assert retrieval_response.status_code == 200
            retrieval_data = retrieval_response.json()

            assert retrieval_data["file_asset_id"] == str(asset.id)
            assert retrieval_data["processing_operation_id"] == processing_operation_id
            assert retrieval_data["source_sha256"] == hashlib.sha256(pdf_content).hexdigest()
            assert retrieval_data["extractor_version"] == "1.0"
            assert retrieval_data["created_at"]
            assert retrieval_data["title"] == "PDF Lifecycle API Integration"
            assert retrieval_data["author"] == "ForgeStruct"
            assert retrieval_data["subject"] == "Complete PDF lifecycle"
            assert retrieval_data["creator"] == "ForgeStruct integration test"
            assert retrieval_data["producer"] == "pypdf"
            assert retrieval_data["page_count"] == 1
            assert retrieval_data["pages"] == [
                {
                    "page_number": 1,
                    "text": "Real PDF integration text.",
                }
            ]

            # 10. Request deletion through the API and run the real purge worker.
            delete_response = await client.delete(f"/files/{asset_id}")

            assert delete_response.status_code == 202
            purge_operation_id = delete_response.json()["operation_id"]
            assert delete_response.json()["status"] == "pending"

            purge_result = await processing_worker.run_once()

            assert purge_result is not None
            assert purge_result.operation_id == UUID(purge_operation_id)
            assert purge_result.outcome == ProcessingExecutionOutcome.COMPLETED
            assert not await storage.exists(storage_key)

            await db_session.refresh(asset)
            assert asset.status == FileAssetStatus.DELETED
            assert asset.storage_key is None
            assert asset.original_filename is None
            assert (
                await db_session.scalar(
                    select(PdfExtraction.id).where(PdfExtraction.file_asset_id == asset_id)
                )
                is None
            )
            assert (
                await db_session.scalar(
                    select(StorageWriteIntent.id).where(
                        StorageWriteIntent.file_asset_id == asset_id
                    )
                )
                is None
            )
            purge_operation = await db_session.get(ProcessingOperation, UUID(purge_operation_id))
            assert purge_operation is not None
            await db_session.refresh(purge_operation)
            assert purge_operation.status == ProcessingOperationStatus.COMPLETED

            deleted_asset_response = await client.get(f"/files/{asset_id}")
            assert deleted_asset_response.status_code == 404
            deleted_content_response = await client.get(f"/files/{asset_id}/content")
            assert deleted_content_response.status_code == 404

    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(require_project_reader, None)
        app.dependency_overrides.pop(require_project_writer, None)
        app.dependency_overrides.pop(require_processing_operation_reader, None)
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_staging_backend, None)
