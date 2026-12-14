import asyncio
from collections.abc import AsyncGenerator
from datetime import datetime
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from backend.app.services.processing_operation_admission import (
    PdfExtractionAlreadyExistsError,
    ProcessingAssetNotAvailableError,
    ProcessingAssetNotFoundError,
    ProcessingOperationAlreadyExistsError,
    admit_pdf_extraction,
)
from sqlalchemy import delete, select


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


async def create_file_asset(
    status: FileAssetStatus = FileAssetStatus.AVAILABLE,
) -> tuple[UUID, UUID, UUID]:
    workspace = Workspace(name=f"Processing Admission Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Processing Admission Project {uuid4()}",
    )
    asset = FileAsset(
        project=project,
        original_filename="document.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"processing-admission/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE if status == FileAssetStatus.DELETED else status,
    )

    async with AsyncSessionFactory() as session:
        session.add(asset)
        await session.flush()
        if status == FileAssetStatus.DELETED:
            deletion_operation = ProcessingOperation(
                file_asset_id=asset.id,
                operation_type=ProcessingOperationType.FILE_PURGE,
                status=ProcessingOperationStatus.PENDING,
            )
            session.add(deletion_operation)
            await session.flush()
            asset.status = FileAssetStatus.DELETED
            asset.deleted_at = datetime(2026, 12, 14)
            asset.deletion_operation_id = deletion_operation.id
            asset.original_filename = None
            asset.original_extension = None
            asset.declared_media_type = None
            asset.size_bytes = 0
            asset.sha256 = None
            asset.storage_backend = None
            asset.storage_key = None
        workspace_id = workspace.id
        project_id = project.id
        asset_id = asset.id
        await session.commit()

    return workspace_id, project_id, asset_id


async def cleanup_file_asset(
    workspace_id: UUID,
    project_id: UUID,
    asset_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == asset_id).with_for_update()
        )
        if asset is not None and asset.status == FileAssetStatus.DELETED:
            asset.status = FileAssetStatus.FAILED
            asset.deleted_at = None
            asset.deletion_operation_id = None
            asset.original_filename = "document.pdf"
            asset.original_extension = ".pdf"
            asset.declared_media_type = "application/pdf"
            asset.size_bytes = 1
            asset.sha256 = "a" * 64
            asset.storage_backend = "local"
            asset.storage_key = f"processing-admission/cleanup-{asset_id}.pdf"
            await session.flush()
        await session.execute(
            delete(ProcessingOperation).where(ProcessingOperation.file_asset_id == asset_id)
        )
        await session.execute(delete(PdfExtraction).where(PdfExtraction.file_asset_id == asset_id))
        await session.execute(delete(FileAsset).where(FileAsset.id == asset_id))
        await session.execute(delete(Project).where(Project.id == project_id))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest_asyncio.fixture(loop_scope="module")
async def file_asset_id(request: pytest.FixtureRequest) -> AsyncGenerator[UUID, None]:
    status: FileAssetStatus = getattr(
        request,
        "param",
        FileAssetStatus.AVAILABLE,
    )
    workspace_id, project_id, asset_id = await create_file_asset(status)

    try:
        yield asset_id
    finally:
        await cleanup_file_asset(workspace_id, project_id, asset_id)


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_persists_pending_pdf_extraction_operation(
    file_asset_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session:
        operation = await admit_pdf_extraction(session, file_asset_id)

    assert operation.id is not None
    assert operation.file_asset_id == file_asset_id
    assert operation.operation_type == ProcessingOperationType.PDF_EXTRACTION
    assert operation.status == ProcessingOperationStatus.PENDING

    async with AsyncSessionFactory() as session:
        persisted_operation = await session.scalar(
            select(ProcessingOperation).where(ProcessingOperation.file_asset_id == file_asset_id)
        )

    assert persisted_operation is not None
    assert persisted_operation.id == operation.id


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_rejects_missing_file_asset() -> None:
    async with AsyncSessionFactory() as session:
        with pytest.raises(ProcessingAssetNotFoundError):
            await admit_pdf_extraction(session, uuid4())


@pytest.mark.parametrize(
    "file_asset_id",
    [
        FileAssetStatus.REGISTERED,
        FileAssetStatus.FAILED,
        FileAssetStatus.DELETED,
    ],
    indirect=True,
)
@pytest.mark.asyncio(loop_scope="module")
async def test_admission_rejects_unavailable_file_asset(file_asset_id: UUID) -> None:
    async with AsyncSessionFactory() as session:
        with pytest.raises(ProcessingAssetNotAvailableError):
            await admit_pdf_extraction(session, file_asset_id)


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_rejects_file_asset_with_existing_pdf_extraction(
    file_asset_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session:
        session.add(PdfExtraction(file_asset_id=file_asset_id, page_count=0))
        await session.commit()

    async with AsyncSessionFactory() as session:
        with pytest.raises(PdfExtractionAlreadyExistsError):
            await admit_pdf_extraction(session, file_asset_id)


@pytest.mark.asyncio(loop_scope="module")
async def test_admission_requires_session_without_active_transaction(
    file_asset_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        with pytest.raises(RuntimeError, match="without an active transaction"):
            await admit_pdf_extraction(session, file_asset_id)


async def admit_with_independent_session(file_asset_id: UUID) -> ProcessingOperation:
    async with AsyncSessionFactory() as session:
        return await admit_pdf_extraction(session, file_asset_id)


@pytest.mark.asyncio(loop_scope="module")
async def test_concurrent_admissions_create_only_one_operation(
    file_asset_id: UUID,
) -> None:
    results = await asyncio.gather(
        admit_with_independent_session(file_asset_id),
        admit_with_independent_session(file_asset_id),
        return_exceptions=True,
    )

    operations = [result for result in results if isinstance(result, ProcessingOperation)]
    failures = [result for result in results if isinstance(result, BaseException)]

    assert len(operations) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], ProcessingOperationAlreadyExistsError)

    async with AsyncSessionFactory() as session:
        persisted_operations = await session.scalars(
            select(ProcessingOperation).where(ProcessingOperation.file_asset_id == file_asset_id)
        )
        assert len(list(persisted_operations)) == 1
