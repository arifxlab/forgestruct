import hashlib
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from backend.app.core.auth import create_access_token, get_auth_db_session
from backend.app.core.authorization import (
    require_file_asset_reader,
    require_file_asset_writer,
    require_processing_operation_reader,
)
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_admission import (
    UnsupportedXlsxAssetFormatError,
    admit_xlsx_extraction,
)
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionLeaseLostError,
    complete_processing_operation,
)
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.xlsx_extraction import (
    XlsxCell,
    XlsxExtractionResult,
    XlsxWorkbookMetadata,
    XlsxWorksheet,
)
from backend.app.storage.local import LocalStorageBackend
from docx import Document
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload


def build_xlsx() -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Transactions"
    worksheet["A1"] = "account"
    worksheet["B3"] = 9007199254740993
    worksheet["C4"] = "=SUM(1,2)"
    workbook.properties.title = "XLSX worker lifecycle"
    workbook.properties.creator = "ForgeStruct integration"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_unsupported_workbook(main_content_type: str) -> bytes:
    source = build_xlsx()
    output = BytesIO()
    with ZipFile(BytesIO(source)) as original, ZipFile(output, "w", ZIP_DEFLATED) as rewritten:
        for info in original.infolist():
            data = original.read(info.filename)
            if info.filename == "[Content_Types].xml":
                root = ElementTree.fromstring(data)
                for override in root:
                    if override.attrib.get("ContentType") == (
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
                    ):
                        override.attrib["ContentType"] = main_content_type
                data = ElementTree.tostring(root, encoding="utf-8")
            rewritten.writestr(info.filename, data)
    return output.getvalue()


def build_damaged_workbook() -> bytes:
    """Return a workbook whose archive is intact but whose content types cannot be decompressed."""

    source = build_xlsx()
    with ZipFile(BytesIO(source)) as archive:
        member = archive.getinfo("[Content_Types].xml")
    start = member.header_offset + 30 + len(member.filename)
    return source[:start] + b"\xff" * 20 + source[start + 20 :]


def build_docx() -> bytes:
    document = Document()
    document.add_paragraph("Unsupported document format")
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
async def test_xlsx_api_worker_atomic_persistence_and_paginated_retrieval(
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
    content = build_xlsx()
    content_hash = hashlib.sha256(content).hexdigest()

    workspace = Workspace(name=f"XLSX Lifecycle Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX Lifecycle Project {uuid4()}")
    db_session.add(project)
    await db_session.flush()
    asset = FileAsset(
        project_id=project.id,
        original_filename="report.xlsx",
        original_extension=".xlsx",
        declared_media_type=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        size_bytes=len(content),
        sha256=content_hash,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(asset)
    await db_session.flush()

    source = tmp_path / "original.xlsx"
    source.write_bytes(content)
    await storage.store(source, asset.storage_key)
    await db_session.commit()

    before_copy = tmp_path / "before.xlsx"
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
            missing_result = await client.get(f"/files/{asset.id}/xlsx-extraction")
            assert missing_result.status_code == 404
            admitted = await client.post(f"/files/{asset.id}/xlsx-extraction")
            assert admitted.status_code == 202
            operation_id = UUID(admitted.json()["id"])
            assert admitted.json()["operation_type"] == "xlsx_extraction"
            assert admitted.json()["status"] == "pending"
            assert (await client.post(f"/files/{asset.id}/xlsx-extraction")).status_code == 409

            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"xlsx-lifecycle-worker-{uuid4()}",
            )
            worker_result = await worker.run_once()
            assert worker_result is not None
            assert worker_result.operation_id == operation_id
            assert worker_result.outcome == ProcessingExecutionOutcome.COMPLETED

            polled = await client.get(f"/processing-operations/{operation_id}")
            assert polled.status_code == 200
            assert polled.json()["status"] == "completed"
            assert polled.json()["operation_type"] == "xlsx_extraction"

            extraction_response = await client.get(f"/files/{asset.id}/xlsx-extraction")
            assert extraction_response.status_code == 200
            extraction_payload = extraction_response.json()
            assert extraction_payload["title"] == "XLSX worker lifecycle"
            assert extraction_payload["creator"] == "ForgeStruct integration"
            assert extraction_payload["file_asset_id"] == str(asset.id)
            assert extraction_payload["processing_operation_id"] == str(operation_id)
            assert extraction_payload["source_sha256"] == content_hash
            assert extraction_payload["extractor_version"] == "1.0"
            assert extraction_payload["created_at"]
            assert [sheet["name"] for sheet in extraction_payload["worksheets"]] == ["Transactions"]
            worksheet_id = extraction_payload["worksheets"][0]["id"]
            assert (
                await client.get(f"/files/{asset.id}/xlsx-extraction/worksheets/{uuid4()}/cells")
            ).status_code == 404
            assert (
                await client.get(
                    f"/files/{asset.id}/xlsx-extraction/worksheets/{worksheet_id}/cells",
                    params={"after_row": 1},
                )
            ).status_code == 422

            first_page = await client.get(
                f"/files/{asset.id}/xlsx-extraction/worksheets/{worksheet_id}/cells",
                params={"limit": 2},
            )
            assert first_page.status_code == 200
            assert [cell["coordinate"] for cell in first_page.json()["items"]] == ["A1", "B3"]
            assert first_page.json()["next_after_row"] == 3
            assert first_page.json()["next_after_column"] == 2
            second_page = await client.get(
                f"/files/{asset.id}/xlsx-extraction/worksheets/{worksheet_id}/cells",
                params={
                    "limit": 2,
                    "after_row": first_page.json()["next_after_row"],
                    "after_column": first_page.json()["next_after_column"],
                },
            )
            assert [cell["coordinate"] for cell in second_page.json()["items"]] == ["C4"]
            assert second_page.json()["next_after_row"] is None
            assert second_page.json()["next_after_column"] is None

        after_copy = tmp_path / "after.xlsx"
        await storage.copy_to(asset.storage_key, after_copy)
        assert after_copy.read_bytes() == before_copy.read_bytes() == content
        assert hashlib.sha256(after_copy.read_bytes()).hexdigest() == content_hash

        async with session_factory() as session:
            extraction = await session.scalar(
                select(XlsxExtraction)
                .options(selectinload(XlsxExtraction.worksheets))
                .where(XlsxExtraction.file_asset_id == asset.id)
            )
            operation = await session.get(ProcessingOperation, operation_id)
        assert extraction is not None
        assert len(extraction.worksheets) == 1
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.COMPLETED
        async with session_factory() as session:
            persisted_cells = (
                await session.scalars(
                    select(XlsxExtractionCell).where(
                        XlsxExtractionCell.worksheet_id == extraction.worksheets[0].id
                    )
                )
            ).all()
        assert len(persisted_cells) == 3
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(require_processing_operation_reader, None)
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_xlsx_worksheet_id_is_scoped_to_authorized_asset_with_real_authorization(
    db_session: AsyncSession,
) -> None:
    settings = get_settings()
    workspace = Workspace(name=f"XLSX asset scope workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX asset scope project {uuid4()}")
    user = User(email=f"xlsx-reader-{uuid4()}@example.test", password_hash="test-hash")
    first_asset = FileAsset(
        project=project,
        original_filename="first.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=f"xlsx-scope/{uuid4()}.xlsx",
        status=FileAssetStatus.AVAILABLE,
    )
    second_asset = FileAsset(
        project=project,
        original_filename="second.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=f"xlsx-scope/{uuid4()}.xlsx",
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add_all(
        [
            user,
            WorkspaceMembership(workspace=workspace, user=user, role=WorkspaceRole.OWNER),
            first_asset,
            second_asset,
        ]
    )
    await db_session.flush()
    first_extraction = XlsxExtraction(file_asset=first_asset, date_system="1900")
    second_extraction = XlsxExtraction(file_asset=second_asset, date_system="1900")
    first_worksheet = XlsxExtractionWorksheet(
        extraction=first_extraction,
        ordinal=0,
        name="First",
        visibility="visible",
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )
    second_worksheet = XlsxExtractionWorksheet(
        extraction=second_extraction,
        ordinal=0,
        name="Second",
        visibility="visible",
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )
    db_session.add_all([first_extraction, second_extraction, first_worksheet, second_worksheet])
    await db_session.flush()
    first_asset_id = first_asset.id
    second_worksheet_id = second_worksheet.id
    await db_session.commit()
    session_factory = create_worker_session_factory(db_session)

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    app.dependency_overrides[get_settings] = lambda: settings
    headers = {"Authorization": f"Bearer {create_access_token(user.id, settings)}"}
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            own_worksheet = await client.get(
                f"/files/{first_asset_id}/xlsx-extraction/worksheets/{first_worksheet.id}/cells",
                headers=headers,
            )
            cross_asset_worksheet = await client.get(
                f"/files/{first_asset_id}/xlsx-extraction/worksheets/{second_worksheet_id}/cells",
                headers=headers,
            )
        assert own_worksheet.status_code == 200
        assert cross_asset_worksheet.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_auth_db_session, None)
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_unsupported_formats_are_rejected_before_xlsx_operation_persistence(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_xlsx_max_input_bytes": 20 * 1024 * 1024,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    workspace = Workspace(name=f"Unsupported XLSX admission workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Unsupported XLSX admission project {uuid4()}")
    arbitrary_zip = BytesIO()
    with ZipFile(arbitrary_zip, "w", ZIP_DEFLATED) as archive:
        archive.writestr("notes.txt", "not an Office document")
    unsupported_files = [
        ("not-pdf.pdf", b"%PDF-1.7\n"),
        ("not-docx.docx", build_docx()),
        ("archive.zip", arbitrary_zip.getvalue()),
        ("damaged.xlsx", build_damaged_workbook()),
        (
            "macro.xlsm",
            build_unsupported_workbook("application/vnd.ms-excel.sheet.macroEnabled.main+xml"),
        ),
        (
            "template.xltx",
            build_unsupported_workbook(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml"
            ),
        ),
        (
            "binary.xlsb",
            build_unsupported_workbook("application/vnd.ms-excel.sheet.binary.macroEnabled.main"),
        ),
    ]
    assets = [
        FileAsset(
            project=project,
            original_filename=name,
            original_extension=Path(name).suffix,
            declared_media_type="application/octet-stream",
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_backend="local",
            storage_key=str(uuid4()),
            status=FileAssetStatus.AVAILABLE,
        )
        for name, content in unsupported_files
    ]
    db_session.add_all(assets)
    await db_session.flush()
    for asset, (_, content) in zip(assets, unsupported_files, strict=True):
        source = tmp_path / f"{asset.id}{asset.original_extension}"
        source.write_bytes(content)
        await storage.store(source, asset.storage_key)
    await db_session.commit()
    asset_ids = [asset.id for asset in assets]
    session_factory = create_worker_session_factory(db_session)

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            for asset_id in asset_ids:
                response = await client.post(f"/files/{asset_id}/xlsx-extraction")
                assert response.status_code == 415

        with pytest.raises(UnsupportedXlsxAssetFormatError):
            async with session_factory() as session:
                await admit_xlsx_extraction(session, asset_ids[0], settings)

        async with session_factory() as session:
            operations = (
                await session.scalars(
                    select(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id.in_(asset_ids),
                        ProcessingOperation.operation_type
                        == ProcessingOperationType.XLSX_EXTRACTION,
                    )
                )
            ).all()
        assert operations == []
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_stale_xlsx_completion_cannot_persist_result(db_session: AsyncSession) -> None:
    workspace = Workspace(name=f"XLSX stale lease workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX stale lease project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="stale.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="a" * 64,
        storage_key=f"xlsx-stale/{uuid4()}.xlsx",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        status=ProcessingOperationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=2,
        lease_owner="current-worker",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    db_session.add(operation)
    await db_session.flush()
    stale_claim = ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="stale-worker",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    result = XlsxExtractionResult(
        metadata=XlsxWorkbookMetadata(
            title=None,
            creator=None,
            created=None,
            modified=None,
            date_system="1900",
        ),
        worksheets=(
            XlsxWorksheet(
                ordinal=0,
                name="Sheet1",
                visibility="visible",
                min_row=None,
                max_row=None,
                min_column=None,
                max_column=None,
                cells=(
                    XlsxCell(
                        row_index=1,
                        column_index=1,
                        coordinate="A1",
                        value_type="string",
                        value="stale",
                        formula=None,
                        cached_value_type=None,
                        cached_value=None,
                    ),
                ),
            ),
        ),
    )

    operation_id = operation.id
    asset_id = asset.id
    await db_session.commit()
    session_factory = create_worker_session_factory(db_session)
    with pytest.raises(ProcessingCompletionLeaseLostError):
        async with session_factory() as session:
            await complete_processing_operation(session, stale_claim, result)

    async with session_factory() as session:
        persisted_operation = await session.get(ProcessingOperation, operation_id)
        persisted_extraction = await session.scalar(
            select(XlsxExtraction).where(XlsxExtraction.file_asset_id == asset_id)
        )
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_extraction is None


@pytest.mark.asyncio
async def test_xlsx_persistence_crosses_500_cell_insert_batch_boundary(
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    lease_expires_at = now + timedelta(minutes=5)
    workspace = Workspace(name=f"XLSX batch workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX batch project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="batch.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="c" * 64,
        storage_key=f"xlsx-batch/{uuid4()}.xlsx",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        status=ProcessingOperationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=1,
        lease_owner="batch-worker",
        lease_expires_at=lease_expires_at,
    )
    db_session.add(operation)
    await db_session.flush()
    claim = ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="batch-worker",
        lease_expires_at=lease_expires_at,
    )
    cells = tuple(
        XlsxCell(
            row_index=row_index,
            column_index=1,
            coordinate=f"A{row_index}",
            value_type="string",
            value=f"value-{row_index}",
            formula=None,
            cached_value_type=None,
            cached_value=None,
        )
        for row_index in range(1, 502)
    )
    result = XlsxExtractionResult(
        metadata=XlsxWorkbookMetadata(
            title=None,
            creator=None,
            created=None,
            modified=None,
            date_system="1900",
        ),
        worksheets=(
            XlsxWorksheet(
                ordinal=0,
                name="Batch",
                visibility="visible",
                min_row=1,
                max_row=501,
                min_column=1,
                max_column=1,
                cells=cells,
            ),
        ),
    )
    operation_id = operation.id
    await db_session.commit()
    session_factory = create_worker_session_factory(db_session)
    async with session_factory() as session:
        await complete_processing_operation(session, claim, result)

    async with session_factory() as session:
        persisted_operation = await session.get(ProcessingOperation, operation_id)
        worksheet_id = await session.scalar(
            select(XlsxExtractionWorksheet.id)
            .join(XlsxExtraction, XlsxExtraction.id == XlsxExtractionWorksheet.extraction_id)
            .where(XlsxExtraction.file_asset_id == asset.id)
        )
        persisted_cell_count = await session.scalar(
            select(XlsxExtractionCell.id).where(XlsxExtractionCell.worksheet_id == worksheet_id)
        )
        all_cells = (
            await session.scalars(
                select(XlsxExtractionCell).where(XlsxExtractionCell.worksheet_id == worksheet_id)
            )
        ).all()
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.COMPLETED
    assert persisted_cell_count is not None
    assert len(all_cells) == 501


@pytest.mark.asyncio
async def test_xlsx_persistence_failure_rolls_back_all_result_rows(
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    lease_expires_at = now + timedelta(minutes=5)
    workspace = Workspace(name=f"XLSX rollback workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX rollback project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="rollback.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="b" * 64,
        storage_key=f"xlsx-rollback/{uuid4()}.xlsx",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        status=ProcessingOperationStatus.PROCESSING,
        attempt_count=1,
        lease_generation=1,
        lease_owner="rollback-worker",
        lease_expires_at=lease_expires_at,
    )
    db_session.add(operation)
    await db_session.flush()
    claim = ProcessingClaim(
        operation_id=operation.id,
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="rollback-worker",
        lease_expires_at=lease_expires_at,
    )
    duplicate_cell = XlsxCell(
        row_index=1,
        column_index=1,
        coordinate="A1",
        value_type="string",
        value="duplicate",
        formula=None,
        cached_value_type=None,
        cached_value=None,
    )
    result = XlsxExtractionResult(
        metadata=XlsxWorkbookMetadata(
            title=None,
            creator=None,
            created=None,
            modified=None,
            date_system="1900",
        ),
        worksheets=(
            XlsxWorksheet(
                ordinal=0,
                name="Sheet1",
                visibility="visible",
                min_row=1,
                max_row=1,
                min_column=1,
                max_column=1,
                cells=(duplicate_cell, duplicate_cell),
            ),
        ),
    )
    operation_id = operation.id
    asset_id = asset.id
    await db_session.commit()
    session_factory = create_worker_session_factory(db_session)

    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            await complete_processing_operation(session, claim, result)

    async with session_factory() as session:
        persisted_operation = await session.get(ProcessingOperation, operation_id)
        persisted_extraction = await session.scalar(
            select(XlsxExtraction).where(XlsxExtraction.file_asset_id == asset_id)
        )
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_extraction is None
