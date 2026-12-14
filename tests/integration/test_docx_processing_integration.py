import hashlib
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.core.authorization import (
    require_file_asset_reader,
    require_file_asset_writer,
    require_processing_operation_reader,
)
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.docx_extraction import DocxExtraction
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.docx_extraction import (
    DocxCoreProperties,
    DocxExtractionBlock,
    DocxExtractionResult,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionLeaseLostError,
    complete_processing_operation,
)
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from docx import Document
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload


def build_docx() -> bytes:
    document = Document()
    document.core_properties.title = "DOCX worker lifecycle"
    document.core_properties.author = "ForgeStruct integration"
    document.core_properties.subject = "End-to-end DOCX extraction"
    document.add_heading("Overview", level=1)
    document.add_paragraph("Extracted paragraph.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Key"
    table.cell(0, 1).text = "Value"
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def create_worker_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


@pytest.mark.asyncio
async def test_docx_api_worker_persistence_and_retrieval_lifecycle(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "staging_local_path": str(tmp_path / "staging"),
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    session_factory = create_worker_session_factory(db_session)
    content = build_docx()

    workspace = Workspace(name=f"DOCX Lifecycle Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"DOCX Lifecycle Project {uuid4()}")
    db_session.add(project)
    await db_session.flush()
    asset = FileAsset(
        project_id=project.id,
        original_filename="report.docx",
        original_extension=".docx",
        declared_media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(asset)
    await db_session.flush()

    source = tmp_path / "original.docx"
    source.write_bytes(content)
    await storage.store(source, asset.storage_key)
    await db_session.commit()

    before_copy = tmp_path / "before.docx"
    await storage.copy_to(asset.storage_key, before_copy)

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[require_processing_operation_reader] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            admitted = await client.post(f"/files/{asset.id}/docx-extraction")
            assert admitted.status_code == 202
            operation_id = admitted.json()["id"]
            assert admitted.json()["operation_type"] == "docx_extraction"

            duplicate = await client.post(f"/files/{asset.id}/docx-extraction")
            assert duplicate.status_code == 409

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"docx-lifecycle-worker-{uuid4()}",
            )
            worker_result = await worker.run_once()
            assert worker_result is not None
            assert worker_result.operation_id == UUID(operation_id)
            assert worker_result.outcome == ProcessingExecutionOutcome.COMPLETED

            operation_status = await client.get(f"/processing-operations/{operation_id}")
            assert operation_status.status_code == 200
            assert operation_status.json()["status"] == "completed"

            result_response = await client.get(f"/files/{asset.id}/docx-extraction")
            assert result_response.status_code == 200
            result = result_response.json()
            assert result["file_asset_id"] == str(asset.id)
            assert result["processing_operation_id"] == operation_id
            assert result["source_sha256"] == hashlib.sha256(content).hexdigest()
            assert result["extractor_version"] == "1.0"
            assert result["created_at"]
            assert result["title"] == "DOCX worker lifecycle"
            assert result["author"] == "ForgeStruct integration"
            assert [(block["block_type"], block["text"]) for block in result["blocks"]] == [
                ("heading", "Overview"),
                ("paragraph", "Extracted paragraph."),
                ("table", ""),
            ]
            assert result["blocks"][2]["table_data"] == [["Key", "Value"]]

        after_copy = tmp_path / "after.docx"
        await storage.copy_to(asset.storage_key, after_copy)
        assert after_copy.read_bytes() == before_copy.read_bytes() == content

        async with session_factory() as session:
            persisted = await session.scalar(
                select(DocxExtraction)
                .options(selectinload(DocxExtraction.blocks))
                .where(DocxExtraction.file_asset_id == asset.id)
            )
            operation = await session.get(ProcessingOperation, UUID(operation_id))
        assert persisted is not None
        assert [block.sequence_number for block in persisted.blocks] == [0, 1, 2]
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.COMPLETED
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(require_processing_operation_reader, None)
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_docx_completion_rejects_stale_fence_without_persisting_result(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name=f"DOCX Fence Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"DOCX Fence Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="fenced.docx",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.DOCX_EXTRACTION,
        status=ProcessingOperationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=2,
        lease_owner="docx-worker-current",
        lease_expires_at=lease_expires_at,
    )
    db_session.add(operation)
    await db_session.flush()
    claim = ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.DOCX_EXTRACTION.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="docx-worker-current",
        lease_expires_at=lease_expires_at,
    )
    result = DocxExtractionResult(
        properties=DocxCoreProperties(
            title="Must roll back",
            subject=None,
            author=None,
            keywords=None,
            comments=None,
            category=None,
            content_status=None,
            identifier=None,
            language=None,
            last_modified_by=None,
            last_printed=None,
            created=None,
            modified=None,
            revision=None,
            version=None,
        ),
        blocks=(
            DocxExtractionBlock(
                sequence_number=0,
                block_type="paragraph",
                style="Normal",
                text="Must roll back",
            ),
        ),
    )

    operation_id = operation.id
    asset_id = asset.id
    await db_session.commit()
    session_factory = create_worker_session_factory(db_session)
    with pytest.raises(ProcessingCompletionLeaseLostError):
        async with session_factory() as session:
            await complete_processing_operation(session, claim, result)

    async with session_factory() as session:
        persisted_operation = await session.get(ProcessingOperation, operation_id)
        persisted_extraction = await session.scalar(
            select(DocxExtraction).where(DocxExtraction.file_asset_id == asset_id)
        )
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_extraction is None
