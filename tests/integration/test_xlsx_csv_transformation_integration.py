import asyncio
import hashlib
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services import xlsx_csv_transformation_admission as transformation_admission
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.xlsx_csv_transformation_admission import (
    admit_xlsx_csv_transformation,
)
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook  # type: ignore[import-untyped]
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


def build_xlsx() -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Transactions"
    worksheet["A1"] = "account"
    worksheet["B3"] = 42
    worksheet["C4"] = "=SUM(1,2)"
    workbook.create_sheet("Empty")
    output = BytesIO()
    workbook.save(output)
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
async def test_xlsx_csv_request_recovers_serves_and_enforces_project_storage_quota(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    content = build_xlsx()
    content_hash = hashlib.sha256(content).hexdigest()
    workspace = Workspace(name=f"XLSX CSV workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"XLSX CSV project {uuid4()}")
    source_asset = FileAsset(
        project=project,
        original_filename="report.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=len(content),
        sha256=content_hash,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    foreign_asset = FileAsset(
        project=project,
        original_filename="foreign.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    unavailable_asset = FileAsset(
        project=project,
        original_filename="unavailable.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="c" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.REGISTERED,
    )
    incomplete_asset = FileAsset(
        project=project,
        original_filename="incomplete.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="f" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    other_project = Project(workspace=workspace, name=f"Other XLSX CSV project {uuid4()}")
    other_asset = FileAsset(
        project=other_project,
        original_filename="other.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=1,
        sha256="d" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add_all(
        [source_asset, foreign_asset, unavailable_asset, incomplete_asset, other_asset]
    )
    await db_session.flush()
    source_extraction = XlsxExtraction(
        file_asset=source_asset,
        date_system="1900",
        source_sha256=content_hash,
    )
    source_worksheet = XlsxExtractionWorksheet(
        extraction=source_extraction,
        ordinal=0,
        name="Transactions",
        visibility="visible",
        min_row=1,
        max_row=4,
        min_column=1,
        max_column=3,
    )
    empty_worksheet = XlsxExtractionWorksheet(
        extraction=source_extraction,
        ordinal=1,
        name="Empty",
        visibility="visible",
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )
    foreign_extraction = XlsxExtraction(file_asset=foreign_asset, date_system="1900")
    foreign_worksheet = XlsxExtractionWorksheet(
        extraction=foreign_extraction,
        ordinal=0,
        name="Foreign",
        visibility="visible",
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )
    other_extraction = XlsxExtraction(file_asset=other_asset, date_system="1900")
    other_worksheet = XlsxExtractionWorksheet(
        extraction=other_extraction,
        ordinal=0,
        name="Other",
        visibility="visible",
        min_row=None,
        max_row=None,
        min_column=None,
        max_column=None,
    )
    db_session.add_all(
        [
            source_extraction,
            source_worksheet,
            empty_worksheet,
            foreign_extraction,
            foreign_worksheet,
            other_extraction,
            other_worksheet,
            XlsxExtractionCell(
                worksheet=source_worksheet,
                row_index=1,
                column_index=1,
                coordinate="A1",
                value_type="string",
                value="account",
            ),
            XlsxExtractionCell(
                worksheet=source_worksheet,
                row_index=3,
                column_index=2,
                coordinate="B3",
                value_type="number",
                value="42",
            ),
            XlsxExtractionCell(
                worksheet=source_worksheet,
                row_index=4,
                column_index=3,
                coordinate="C4",
                value_type="formula",
                value=None,
                formula="=SUM(1,2)",
            ),
            ProcessingOperation(
                file_asset=source_asset,
                operation_type=ProcessingOperationType.XLSX_EXTRACTION,
                operation_key="default",
                status=ProcessingOperationStatus.COMPLETED,
            ),
            ProcessingOperation(
                file_asset=foreign_asset,
                operation_type=ProcessingOperationType.XLSX_EXTRACTION,
                operation_key="default",
                status=ProcessingOperationStatus.COMPLETED,
            ),
            ProcessingOperation(
                file_asset=other_asset,
                operation_type=ProcessingOperationType.XLSX_EXTRACTION,
                operation_key="default",
                status=ProcessingOperationStatus.COMPLETED,
            ),
        ]
    )
    await db_session.flush()
    source_asset_id = source_asset.id
    foreign_worksheet_id = foreign_worksheet.id
    unavailable_asset_id = unavailable_asset.id
    source_worksheet_id = source_worksheet.id
    empty_worksheet_id = empty_worksheet.id
    foreign_asset_id = foreign_asset.id
    incomplete_asset_id = incomplete_asset.id
    other_asset_id = other_asset.id
    other_project_id = other_project.id
    other_worksheet_id = other_worksheet.id
    source_storage_key = source_asset.storage_key
    source_before = tmp_path / "source-before.xlsx"
    staged_source = tmp_path / "source.xlsx"
    staged_source.write_bytes(content)
    await storage.store(staged_source, source_storage_key)
    await db_session.commit()

    session_factory = create_worker_session_factory(db_session)
    async with session_factory() as session:
        source_cells_before = list(
            await session.scalars(
                select(XlsxExtractionCell)
                .where(XlsxExtractionCell.worksheet_id == source_worksheet_id)
                .order_by(XlsxExtractionCell.row_index, XlsxExtractionCell.column_index)
            )
        )
        source_cell_snapshot = [
            (
                cell.id,
                cell.row_index,
                cell.column_index,
                cell.coordinate,
                cell.value_type,
                cell.value,
                cell.formula,
                cell.cached_value_type,
                cell.cached_value,
            )
            for cell in source_cells_before
        ]

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[require_file_asset_reader] = lambda: None
    app.dependency_overrides[require_file_asset_writer] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings
    expected_csv = b"account,,\r\n,,\r\n,42,\r\n,,\r\n"

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"xlsx-csv-worker-{uuid4()}",
            )
            wrong_source_worksheet = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(foreign_worksheet_id)},
                headers={"Idempotency-Key": "foreign-worksheet"},
            )
            assert wrong_source_worksheet.status_code == 404

            unavailable_source = await client.post(
                f"/files/{unavailable_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(source_worksheet_id)},
                headers={"Idempotency-Key": "unavailable-source"},
            )
            assert unavailable_source.status_code == 409

            incomplete_extraction = await client.post(
                f"/files/{incomplete_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(foreign_worksheet_id)},
                headers={"Idempotency-Key": "incomplete-extraction"},
            )
            assert incomplete_extraction.status_code == 409

            request_payload = {"worksheet_id": str(source_worksheet_id)}
            admitted = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json=request_payload,
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert admitted.status_code == 202
            transformation_id = UUID(admitted.json()["id"])
            operation_id = UUID(admitted.json()["processing_operation_id"])
            assert admitted.json()["processing_operation_status"] == "pending"

            replay = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json=request_payload,
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert replay.status_code == 202
            assert replay.json()["id"] == str(transformation_id)

            conflict = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(empty_worksheet_id)},
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert conflict.status_code == 409

            same_project_different_source = await client.post(
                f"/files/{foreign_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(foreign_worksheet_id)},
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert same_project_different_source.status_code == 409

            wrong_source_status = await client.get(
                f"/files/{foreign_asset.id}/xlsx-csv-transformations/{transformation_id}",
            )
            assert wrong_source_status.status_code == 404

            recovered_object = tmp_path / "recovered.csv"
            recovered_object.write_bytes(expected_csv)
            await storage.store(recovered_object, str(transformation_id))
            async with session_factory() as session:
                operation = await session.get(ProcessingOperation, operation_id)
                assert operation is not None
                operation.status = ProcessingOperationStatus.PROCESSING
                operation.attempt_count = 1
                operation.lease_generation = 1
                operation.lease_owner = "expired-worker"
                operation.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
                recovered_intent = await session.scalar(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id == transformation_id,
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    )
                )
                assert recovered_intent is not None
                recovered_intent.state = StorageWriteIntentState.WRITING
                recovered_intent.size_bytes = None
                recovered_intent.write_started_at = datetime.now(UTC)
                await session.commit()

            recovered_work = await worker.run_once()
            assert recovered_work is not None
            assert recovered_work.operation_id == operation_id
            assert recovered_work.outcome == ProcessingExecutionOutcome.COMPLETED

            status_response = await client.get(
                f"/files/{source_asset_id}/xlsx-csv-transformations/{transformation_id}",
            )
            assert status_response.status_code == 200
            status_payload = status_response.json()
            assert status_payload["processing_operation_status"] == "completed"
            assert status_payload["processing_operation_attempt_count"] == 2
            output_asset_id = UUID(status_payload["output_file_asset_id"])
            assert status_payload["output_file_asset"]["project_id"] == str(project.id)
            assert status_payload["output_file_asset"]["declared_media_type"] == "text/csv"

            downloaded = await client.get(
                f"/files/{source_asset_id}/xlsx-csv-transformations/{transformation_id}/content",
            )
            assert downloaded.status_code == 200
            assert downloaded.content == expected_csv
            assert downloaded.headers["content-type"].startswith("text/csv")
            assert "attachment" in downloaded.headers["content-disposition"]

            replay_after_completion = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json=request_payload,
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert replay_after_completion.status_code == 202
            assert replay_after_completion.json()["output_file_asset_id"] == str(output_asset_id)

            settings.storage_project_quota_bytes = len(content) + 3 + len(expected_csv)
            quota_limited_submission = await client.post(
                f"/files/{source_asset_id}/xlsx-csv-transformations",
                json=request_payload,
                headers={"Idempotency-Key": "project-storage-quota"},
            )
            assert quota_limited_submission.status_code == 202
            quota_transformation_id = UUID(quota_limited_submission.json()["id"])
            quota_operation_id = UUID(quota_limited_submission.json()["processing_operation_id"])
            quota_work = await worker.run_once()
            assert quota_work is not None
            assert quota_work.operation_id == quota_operation_id
            assert quota_work.outcome == ProcessingExecutionOutcome.FAILED

            async with session_factory() as session:
                quota_operation = await session.get(ProcessingOperation, quota_operation_id)
                quota_intent = await session.scalar(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id == quota_transformation_id,
                        StorageWriteIntent.object_kind
                        == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                    )
                )
                assert quota_operation is not None
                assert quota_intent is not None
                assert quota_operation.last_error_code == "PROJECT_STORAGE_QUOTA_EXCEEDED"
                assert quota_intent.size_bytes == 0
                assert quota_intent.state.value == "reserved"

            other_project_submission = await client.post(
                f"/files/{other_asset_id}/xlsx-csv-transformations",
                json={"worksheet_id": str(other_worksheet_id)},
                headers={"Idempotency-Key": "report-transactions"},
            )
            assert other_project_submission.status_code == 202
            other_transformation_id = UUID(other_project_submission.json()["id"])
            assert other_transformation_id != transformation_id

        async with session_factory() as session:
            other_transformation = await session.get(
                XlsxCsvTransformation,
                other_transformation_id,
            )
            assert other_transformation is not None
            assert other_transformation.project_id == other_project_id
            transformation_count = await session.scalar(
                select(func.count())
                .select_from(XlsxCsvTransformation)
                .where(
                    XlsxCsvTransformation.project_id == other_project_id,
                    XlsxCsvTransformation.idempotency_key == "report-transactions",
                )
            )
            assert transformation_count == 1

        async with session_factory() as session:
            source_after = await session.get(FileAsset, source_asset_id)
            output_asset = await session.get(FileAsset, output_asset_id)
            transformation = await session.get(XlsxCsvTransformation, transformation_id)
            operation = await session.get(ProcessingOperation, operation_id)
            output_intent = await session.scalar(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.transformation_id == transformation_id,
                    StorageWriteIntent.object_kind
                    == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                )
            )
            cells = list(
                await session.scalars(
                    select(XlsxExtractionCell)
                    .where(XlsxExtractionCell.worksheet_id == source_worksheet_id)
                    .order_by(XlsxExtractionCell.row_index, XlsxExtractionCell.column_index)
                )
            )
            assert source_after is not None
            assert output_asset is not None
            assert transformation is not None
            assert operation is not None
            assert output_intent is not None
            assert transformation.project_id == project.id
            assert source_after.project_id == project.id
            assert source_after.original_filename == "report.xlsx"
            assert source_after.size_bytes == len(content)
            assert source_after.sha256 == content_hash
            assert source_after.status == FileAssetStatus.AVAILABLE
            assert output_asset.id != source_after.id
            assert output_asset.project_id == source_after.project_id
            assert output_asset.original_extension == ".csv"
            assert output_asset.declared_media_type == "text/csv"
            assert output_asset.size_bytes == len(expected_csv)
            assert output_intent.size_bytes == len(expected_csv)
            assert output_asset.sha256 == hashlib.sha256(expected_csv).hexdigest()
            assert output_asset.storage_key == str(transformation_id)
            assert transformation.source_file_asset_id == source_asset_id
            assert transformation.worksheet_id == source_worksheet_id
            assert transformation.output_file_asset_id == output_asset_id
            assert operation.status == ProcessingOperationStatus.COMPLETED
            assert len(cells) == 3
            assert [
                (
                    cell.id,
                    cell.row_index,
                    cell.column_index,
                    cell.coordinate,
                    cell.value_type,
                    cell.value,
                    cell.formula,
                    cell.cached_value_type,
                    cell.cached_value,
                )
                for cell in cells
            ] == source_cell_snapshot

        await storage.copy_to(source_storage_key, source_before)
        assert source_before.read_bytes() == content
        assert hashlib.sha256(source_before.read_bytes()).hexdigest() == content_hash
        output_copy = tmp_path / "verified-output.csv"
        await storage.copy_to(str(transformation_id), output_copy)
        assert output_copy.read_bytes() == expected_csv
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_file_asset_reader, None)
        app.dependency_overrides.pop(require_file_asset_writer, None)
        app.dependency_overrides.pop(get_settings, None)


@pytest.mark.asyncio
async def test_concurrent_same_project_admissions_create_one_transformation_and_operation() -> None:
    settings = get_settings()
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    identifiers: dict[str, UUID] = {}

    try:
        async with session_factory() as session:
            workspace = Workspace(name=f"Concurrent XLSX CSV workspace {uuid4()}")
            project = Project(workspace=workspace, name=f"Concurrent XLSX CSV project {uuid4()}")
            source_asset = FileAsset(
                project=project,
                original_filename="concurrent.xlsx",
                original_extension=".xlsx",
                declared_media_type=(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
                size_bytes=1,
                sha256="e" * 64,
                storage_backend="local",
                storage_key=str(uuid4()),
                status=FileAssetStatus.AVAILABLE,
            )
            extraction = XlsxExtraction(file_asset=source_asset, date_system="1900")
            worksheet = XlsxExtractionWorksheet(
                extraction=extraction,
                ordinal=0,
                name="Concurrent",
                visibility="visible",
                min_row=None,
                max_row=None,
                min_column=None,
                max_column=None,
            )
            extraction_operation = ProcessingOperation(
                file_asset=source_asset,
                operation_type=ProcessingOperationType.XLSX_EXTRACTION,
                operation_key="default",
                status=ProcessingOperationStatus.COMPLETED,
            )
            session.add_all(
                [workspace, project, source_asset, extraction, worksheet, extraction_operation]
            )
            await session.flush()
            identifiers = {
                "workspace_id": workspace.id,
                "project_id": project.id,
                "source_asset_id": source_asset.id,
                "worksheet_id": worksheet.id,
            }
            await session.commit()

        async def submit_request() -> XlsxCsvTransformation:
            async with session_factory() as session:
                return await admit_xlsx_csv_transformation(
                    session,
                    source_file_asset_id=identifiers["source_asset_id"],
                    worksheet_id=identifiers["worksheet_id"],
                    idempotency_key="concurrent-same-project-key",
                )

        first, second = await asyncio.gather(submit_request(), submit_request())
        assert first.id == second.id

        async with session_factory() as session:
            transformations = list(
                await session.scalars(
                    select(XlsxCsvTransformation).where(
                        XlsxCsvTransformation.project_id == identifiers["project_id"],
                        XlsxCsvTransformation.idempotency_key == "concurrent-same-project-key",
                    )
                )
            )
            operations = list(
                await session.scalars(
                    select(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id == identifiers["source_asset_id"],
                        ProcessingOperation.operation_type
                        == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
                    )
                )
            )
            assert len(transformations) == 1
            assert len(operations) == 1
            assert transformations[0].processing_operation_id == operations[0].id
    finally:
        if identifiers:
            async with session_factory() as session:
                await session.execute(
                    delete(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id.in_(
                            select(XlsxCsvTransformation.id).where(
                                XlsxCsvTransformation.project_id == identifiers["project_id"]
                            )
                        )
                    )
                )
                await session.execute(
                    delete(XlsxCsvTransformation).where(
                        XlsxCsvTransformation.project_id == identifiers["project_id"]
                    )
                )
                await session.execute(
                    delete(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id == identifiers["source_asset_id"]
                    )
                )
                await session.execute(
                    delete(XlsxExtractionCell).where(
                        XlsxExtractionCell.worksheet_id == identifiers["worksheet_id"]
                    )
                )
                await session.execute(
                    delete(XlsxExtractionWorksheet).where(
                        XlsxExtractionWorksheet.id == identifiers["worksheet_id"]
                    )
                )
                await session.execute(
                    delete(XlsxExtraction).where(
                        XlsxExtraction.file_asset_id == identifiers["source_asset_id"]
                    )
                )
                await session.execute(
                    delete(FileAsset).where(FileAsset.id == identifiers["source_asset_id"])
                )
                await session.execute(
                    delete(Project).where(Project.id == identifiers["project_id"])
                )
                await session.execute(
                    delete(Workspace).where(Workspace.id == identifiers["workspace_id"])
                )
                await session.commit()
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_conflicting_requests_recover_project_idempotency_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    workspace_id: UUID | None = None
    project_id: UUID | None = None
    source_asset_ids: tuple[UUID, UUID] | None = None
    extraction_ids: tuple[UUID, UUID] | None = None
    worksheet_ids: tuple[UUID, UUID] | None = None
    dependency_overrides = {
        get_db_session: app.dependency_overrides.get(get_db_session),
        require_file_asset_writer: app.dependency_overrides.get(require_file_asset_writer),
    }

    try:
        async with session_factory() as session:
            workspace = Workspace(name=f"Conflicting XLSX CSV workspace {uuid4()}")
            project = Project(
                workspace=workspace,
                name=f"Conflicting XLSX CSV project {uuid4()}",
            )
            source_assets: list[FileAsset] = []
            extractions: list[XlsxExtraction] = []
            worksheets: list[XlsxExtractionWorksheet] = []
            session.add_all([workspace, project])

            for ordinal in range(2):
                source_asset = FileAsset(
                    project=project,
                    original_filename=f"conflicting-{ordinal}.xlsx",
                    original_extension=".xlsx",
                    declared_media_type=(
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    ),
                    size_bytes=1,
                    sha256=str(ordinal) * 64,
                    storage_backend="local",
                    storage_key=str(uuid4()),
                    status=FileAssetStatus.AVAILABLE,
                )
                extraction = XlsxExtraction(file_asset=source_asset, date_system="1900")
                worksheet = XlsxExtractionWorksheet(
                    extraction=extraction,
                    ordinal=0,
                    name=f"Worksheet {ordinal}",
                    visibility="visible",
                    min_row=None,
                    max_row=None,
                    min_column=None,
                    max_column=None,
                )
                extraction_operation = ProcessingOperation(
                    file_asset=source_asset,
                    operation_type=ProcessingOperationType.XLSX_EXTRACTION,
                    operation_key="default",
                    status=ProcessingOperationStatus.COMPLETED,
                )
                session.add_all([source_asset, extraction, worksheet, extraction_operation])
                source_assets.append(source_asset)
                extractions.append(extraction)
                worksheets.append(worksheet)

            await session.flush()
            workspace_id = workspace.id
            project_id = project.id
            source_asset_ids = (source_assets[0].id, source_assets[1].id)
            extraction_ids = (extractions[0].id, extractions[1].id)
            worksheet_ids = (worksheets[0].id, worksheets[1].id)
            await session.commit()

        assert source_asset_ids is not None
        assert worksheet_ids is not None
        original_lookup = transformation_admission._existing_transformation
        initial_lookups = 0
        initial_lookup_barrier = asyncio.Barrier(2)

        async def await_both_initial_lookups(
            session: AsyncSession,
            *,
            project_id: UUID,
            source_file_asset_id: UUID,
            worksheet_id: UUID,
            idempotency_key: str,
        ) -> XlsxCsvTransformation | None:
            nonlocal initial_lookups
            existing = await original_lookup(
                session,
                project_id=project_id,
                source_file_asset_id=source_file_asset_id,
                worksheet_id=worksheet_id,
                idempotency_key=idempotency_key,
            )
            initial_lookups += 1
            assert existing is None
            await asyncio.wait_for(initial_lookup_barrier.wait(), timeout=20)
            return existing

        monkeypatch.setattr(
            transformation_admission,
            "_existing_transformation",
            await_both_initial_lookups,
        )

        async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = override_db_session
        app.dependency_overrides[require_file_asset_writer] = lambda: None

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            responses = await asyncio.gather(
                *(
                    client.post(
                        f"/files/{source_asset_id}/xlsx-csv-transformations",
                        json={"worksheet_id": str(worksheet_id)},
                        headers={"Idempotency-Key": "concurrent-conflicting-key"},
                    )
                    for source_asset_id, worksheet_id in zip(
                        source_asset_ids,
                        worksheet_ids,
                        strict=True,
                    )
                )
            )

        assert initial_lookups == 2
        assert len(responses) == 2
        accepted = next(response for response in responses if response.status_code == 202)
        conflict = next(response for response in responses if response.status_code == 409)
        assert conflict.json()["error"]["code"] == "conflict"
        accepted_payload = accepted.json()
        winning_source_asset_id = UUID(accepted_payload["source_file_asset_id"])
        winning_operation_id = UUID(accepted_payload["processing_operation_id"])
        assert winning_source_asset_id in source_asset_ids

        async with session_factory() as session:
            transformations = list(
                await session.scalars(
                    select(XlsxCsvTransformation).where(
                        XlsxCsvTransformation.project_id == project_id,
                        XlsxCsvTransformation.idempotency_key == "concurrent-conflicting-key",
                    )
                )
            )
            operations = list(
                await session.scalars(
                    select(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id.in_(source_asset_ids),
                        ProcessingOperation.operation_type
                        == ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
                    )
                )
            )

        assert len(transformations) == 1
        assert len(operations) == 1
        assert transformations[0].source_file_asset_id == winning_source_asset_id
        assert transformations[0].processing_operation_id == winning_operation_id
        assert operations[0].file_asset_id == winning_source_asset_id
        assert operations[0].id == winning_operation_id
    finally:
        for dependency, override in dependency_overrides.items():
            if override is None:
                app.dependency_overrides.pop(dependency, None)
            else:
                app.dependency_overrides[dependency] = override

        if (
            workspace_id is not None
            and project_id is not None
            and source_asset_ids is not None
            and extraction_ids is not None
            and worksheet_ids is not None
        ):
            async with session_factory() as session:
                await session.execute(
                    delete(StorageWriteIntent).where(
                        StorageWriteIntent.transformation_id.in_(
                            select(XlsxCsvTransformation.id).where(
                                XlsxCsvTransformation.project_id == project_id
                            )
                        )
                    )
                )
                await session.execute(
                    delete(XlsxCsvTransformation).where(
                        XlsxCsvTransformation.project_id == project_id
                    )
                )
                await session.execute(
                    delete(ProcessingOperation).where(
                        ProcessingOperation.file_asset_id.in_(source_asset_ids)
                    )
                )
                await session.execute(
                    delete(XlsxExtractionCell).where(
                        XlsxExtractionCell.worksheet_id.in_(worksheet_ids)
                    )
                )
                await session.execute(
                    delete(XlsxExtractionWorksheet).where(
                        XlsxExtractionWorksheet.id.in_(worksheet_ids)
                    )
                )
                await session.execute(
                    delete(XlsxExtraction).where(XlsxExtraction.id.in_(extraction_ids))
                )
                await session.execute(delete(FileAsset).where(FileAsset.id.in_(source_asset_ids)))
                await session.execute(delete(Project).where(Project.id == project_id))
                await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
                await session.commit()
        await engine.dispose()
