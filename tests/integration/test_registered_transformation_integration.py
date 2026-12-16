import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from backend.app.core.config import get_settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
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
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.transformation_adapters import serialize_csv_as_xlsx
from backend.app.services.transformation_engine import TransformationFormat, TransformationInput
from backend.app.services.xlsx_csv_transformation_admission import (
    admit_registered_transformation,
)
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import LocalStorageBackend
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest.mark.asyncio
async def test_registered_json_html_lifecycle_publication_and_failure(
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
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    valid_source = b'{"tag":"<script>unsafe()</script>"}'
    invalid_source = b'{"broken":'
    source_key = str(uuid4())
    invalid_source_key = str(uuid4())
    for filename, key, content in (
        ("report.json", source_key, valid_source),
        ("invalid.json", invalid_source_key, invalid_source),
    ):
        staged_path = tmp_path / filename
        staged_path.write_bytes(content)
        await storage.store(staged_path, key)

    workspace = Workspace(name=f"Registered transformation workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Registered transformation project {uuid4()}")
    source_asset = FileAsset(
        project=project,
        original_filename="report.json",
        original_extension=".json",
        declared_media_type="application/json",
        size_bytes=len(valid_source),
        sha256=hashlib.sha256(valid_source).hexdigest(),
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    invalid_asset = FileAsset(
        project=project,
        original_filename="invalid.json",
        original_extension=".json",
        declared_media_type="application/json",
        size_bytes=len(invalid_source),
        sha256=hashlib.sha256(invalid_source).hexdigest(),
        storage_backend="local",
        storage_key=invalid_source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add_all([workspace, project, source_asset, invalid_asset])
    await db_session.flush()
    await db_session.commit()
    source_sha256 = source_asset.sha256
    assert source_sha256 is not None

    transformation = await admit_registered_transformation(
        db_session,
        source_file_asset_id=source_asset.id,
        transformation_identifier="json-to-html",
        idempotency_key="registered-html-1",
        options={"encoding": "utf-8-sig"},
    )
    replay = await admit_registered_transformation(
        db_session,
        source_file_asset_id=source_asset.id,
        transformation_identifier="json-to-html",
        idempotency_key="registered-html-1",
        options={"encoding": "utf-8-sig"},
    )
    assert replay.id == transformation.id
    assert transformation.worksheet_id is None

    worker = ProcessingOperationWorker(
        session_factory=session_factory,
        settings=settings,
        worker_id=f"registered-transformation-worker-{uuid4()}",
    )
    execution = await worker.run_once()
    assert execution is not None
    assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

    async with session_factory() as session:
        completed = await session.get(XlsxCsvTransformation, transformation.id)
        source_after = await session.get(FileAsset, source_asset.id)
        assert completed is not None
        assert completed.output_file_asset_id is not None
        output_asset = await session.get(FileAsset, completed.output_file_asset_id)
        operation = await session.get(ProcessingOperation, completed.processing_operation_id)
        intent = await session.scalar(
            select(StorageWriteIntent).where(
                StorageWriteIntent.transformation_id == transformation.id
            )
        )
        assert source_after is not None
        assert source_after.sha256 == source_sha256
        assert source_after.size_bytes == len(valid_source)
        assert output_asset is not None
        assert output_asset.original_filename == "report.html"
        assert output_asset.declared_media_type == "text/html"
        assert output_asset.storage_backend is not None
        assert output_asset.storage_key is not None
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.COMPLETED
        assert intent is not None
        assert intent.state == StorageWriteIntentState.PUBLISHED

    download_path = tmp_path / "downloaded.html"
    await create_storage_backend_for(output_asset.storage_backend, settings).copy_to(
        output_asset.storage_key,
        download_path,
    )
    downloaded = download_path.read_bytes()
    assert b"&lt;script&gt;" in downloaded
    assert b"<script>" not in downloaded
    assert hashlib.sha256(downloaded).hexdigest() == output_asset.sha256

    failed_transformation = await admit_registered_transformation(
        db_session,
        source_file_asset_id=invalid_asset.id,
        transformation_identifier="json-to-html",
        idempotency_key="registered-html-invalid",
        options={"encoding": "utf-8-sig"},
    )
    failed_execution = await worker.run_once()
    assert failed_execution is not None
    assert failed_execution.outcome == ProcessingExecutionOutcome.FAILED
    async with session_factory() as session:
        failed_operation = await session.get(
            ProcessingOperation,
            failed_transformation.processing_operation_id,
        )
        failed_record = await session.get(XlsxCsvTransformation, failed_transformation.id)
        assert failed_operation is not None
        assert failed_operation.status == ProcessingOperationStatus.FAILED
        assert failed_operation.last_error_code == "TRANSFORMATION_MALFORMED_INPUT"
        assert failed_record is not None
        assert failed_record.output_file_asset_id is None


@pytest.mark.asyncio
async def test_added_registered_pairs_publish_outputs_through_the_worker(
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
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    csv_content = b"name,value\nalpha,1\nbeta,2\n"
    json_content = b'[{"item":"=1+1","qty":2}]'
    workbook_buffer = BytesIO()
    source_workbook = Workbook()
    source_worksheet = source_workbook.active
    assert source_worksheet is not None
    source_worksheet.title = "Data"
    source_worksheet["A1"] = "spreadsheet"
    source_worksheet["B2"] = "=SUM(1,2)"
    source_workbook.save(workbook_buffer)
    xlsx_content = workbook_buffer.getvalue()

    source_specs = [
        ("rows.csv", ".csv", "text/csv", csv_content),
        ("records.json", ".json", "application/json", json_content),
        (
            "source.xlsx",
            ".xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            xlsx_content,
        ),
    ]
    workspace = Workspace(name=f"Registered pair workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Registered pair project {uuid4()}")
    assets: dict[str, FileAsset] = {}
    for filename, extension, media_type, content in source_specs:
        key = str(uuid4())
        staged = tmp_path / filename
        staged.write_bytes(content)
        await storage.store(staged, key)
        assets[extension] = FileAsset(
            project=project,
            original_filename=filename,
            original_extension=extension,
            declared_media_type=media_type,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_backend="local",
            storage_key=key,
            status=FileAssetStatus.AVAILABLE,
        )

    xlsx_asset = assets[".xlsx"]
    extraction_operation = ProcessingOperation(
        id=uuid4(),
        file_asset=xlsx_asset,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        operation_key="default",
        status=ProcessingOperationStatus.COMPLETED,
    )
    extraction = XlsxExtraction(
        file_asset=xlsx_asset,
        processing_operation_id=extraction_operation.id,
        source_sha256=xlsx_asset.sha256,
        date_system="1900",
    )
    worksheet = XlsxExtractionWorksheet(
        extraction=extraction,
        ordinal=0,
        name="Data",
        visibility="visible",
        min_row=1,
        max_row=2,
        min_column=1,
        max_column=2,
    )
    worksheet.cells.extend(
        [
            XlsxExtractionCell(
                row_index=1,
                column_index=1,
                coordinate="A1",
                value_type="string",
                value="spreadsheet",
            ),
            XlsxExtractionCell(
                row_index=2,
                column_index=2,
                coordinate="B2",
                value_type="formula",
                formula="=SUM(1,2)",
                cached_value_type=None,
                cached_value=None,
            ),
        ]
    )
    db_session.add_all([workspace, project, *assets.values(), extraction_operation, extraction])
    await db_session.flush()
    await db_session.commit()

    csv_asset = assets[".csv"]
    json_asset = assets[".json"]
    conversions = [
        (
            csv_asset,
            "csv-to-xlsx",
            {"encoding": "utf-8-sig", "delimiter": ","},
            ".xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (
            json_asset,
            "json-to-xlsx",
            {"encoding": "utf-8-sig"},
            ".xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (xlsx_asset, "xlsx-to-json", {}, ".json", "application/json"),
        (
            csv_asset,
            "csv-to-html",
            {"encoding": "utf-8-sig", "delimiter": ",", "has_header": True},
            ".html",
            "text/html",
        ),
    ]
    worker = ProcessingOperationWorker(
        session_factory=session_factory,
        settings=settings,
        worker_id=f"registered-pairs-worker-{uuid4()}",
    )
    for index, (asset, identifier, options, extension, media_type) in enumerate(conversions):
        transformation = await admit_registered_transformation(
            db_session,
            source_file_asset_id=asset.id,
            transformation_identifier=identifier,
            idempotency_key=f"registered-pair-{index}",
            options=options,
        )
        execution = await worker.run_once()
        assert execution is not None
        assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

        async with session_factory() as session:
            persisted = await session.get(XlsxCsvTransformation, transformation.id)
            assert persisted is not None
            assert persisted.output_file_asset_id is not None
            output_asset = await session.get(FileAsset, persisted.output_file_asset_id)
            intent = await session.scalar(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.transformation_id == transformation.id
                )
            )
            assert output_asset is not None
            assert output_asset.original_extension == extension
            assert output_asset.declared_media_type == media_type
            assert output_asset.storage_key is not None
            assert output_asset.storage_backend is not None
            assert output_asset.sha256 is not None
            assert intent is not None
            assert intent.state == StorageWriteIntentState.PUBLISHED

        downloaded_path = tmp_path / f"output-{index}{extension}"
        await storage.copy_to(output_asset.storage_key, downloaded_path)
        content = downloaded_path.read_bytes()
        assert hashlib.sha256(content).hexdigest() == output_asset.sha256
        if extension == ".xlsx":
            output_workbook = load_workbook(BytesIO(content), data_only=False)
            output_sheet = output_workbook.active
            assert output_sheet is not None
            assert output_sheet.max_row >= 1
            if identifier == "csv-to-xlsx":
                assert output_sheet["A1"].value == "name"
                assert output_sheet["A2"].value == "alpha"
            else:
                assert output_sheet["A2"].value == "'=1+1"
                assert output_sheet["A2"].data_type == "s"
            output_workbook.close()
        elif extension == ".json":
            result = json.loads(content)
            cells = result["worksheets"][0]["cells"]
            assert {"row": 1, "column": 1, "value": "spreadsheet"} in cells
            assert {"row": 2, "column": 2, "value": None} in cells
        else:
            assert b"<th>name</th>" in content
            assert b"<td>alpha</td>" in content


@pytest.mark.asyncio
async def test_csv_to_xlsx_worker_recovers_after_output_storage_write(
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
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    source_content = b"name,value\nalpha,1\n"
    source_key = str(uuid4())
    staged_source = tmp_path / "source.csv"
    staged_source.write_bytes(source_content)
    await storage.store(staged_source, source_key)

    workspace = Workspace(name=f"CSV XLSX recovery workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"CSV XLSX recovery project {uuid4()}")
    source_asset = FileAsset(
        project=project,
        original_filename="source.csv",
        original_extension=".csv",
        declared_media_type="text/csv",
        size_bytes=len(source_content),
        sha256=hashlib.sha256(source_content).hexdigest(),
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add_all([workspace, project, source_asset])
    await db_session.flush()
    await db_session.commit()

    transformation = await admit_registered_transformation(
        db_session,
        source_file_asset_id=source_asset.id,
        transformation_identifier="csv-to-xlsx",
        idempotency_key="csv-xlsx-recovery",
        options={"encoding": "utf-8-sig", "delimiter": ","},
    )
    await db_session.commit()

    transformation_input = TransformationInput(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.XLSX,
        payload=source_content,
        options={
            "encoding": "utf-8-sig",
            "delimiter": ",",
            "max_rows": min(settings.processing_csv_max_rows, 1_048_575),
            "max_columns": min(settings.processing_csv_max_columns, 16_384),
            "max_cells": settings.processing_csv_max_cells,
            "max_cell_bytes": settings.processing_csv_max_cell_bytes,
            "max_output_bytes": settings.processing_xlsx_max_output_bytes,
        },
    )
    previous_output = serialize_csv_as_xlsx(transformation_input)
    stored_output = tmp_path / "previous-output.xlsx"
    stored_output.write_bytes(previous_output)
    await storage.store(stored_output, str(transformation.id))

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, transformation.processing_operation_id)
        assert operation is not None
        operation.status = ProcessingOperationStatus.PROCESSING
        operation.attempt_count = 1
        operation.lease_generation = 1
        operation.lease_owner = "interrupted-worker"
        operation.lease_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await session.commit()

    await asyncio.sleep(1.1)
    retry_output = serialize_csv_as_xlsx(transformation_input)
    with (
        ZipFile(BytesIO(previous_output)) as previous_archive,
        ZipFile(BytesIO(retry_output)) as retry_archive,
    ):
        differing_members = [
            (
                name,
                previous_archive.read(name),
                retry_archive.read(name),
            )
            for name in previous_archive.namelist()
            if previous_archive.read(name) != retry_archive.read(name)
        ]
    assert not differing_members, differing_members
    assert retry_output == previous_output
    worker = ProcessingOperationWorker(
        session_factory=session_factory,
        settings=settings,
        worker_id=f"csv-xlsx-recovery-worker-{uuid4()}",
    )
    execution = await worker.run_once()
    assert execution is not None
    assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

    async with session_factory() as session:
        persisted = await session.get(XlsxCsvTransformation, transformation.id)
        source_after = await session.get(FileAsset, source_asset.id)
        operation = await session.get(ProcessingOperation, transformation.processing_operation_id)
        assert persisted is not None
        assert source_after is not None
        assert operation is not None
        assert persisted.output_file_asset_id is not None
        output_asset = await session.get(FileAsset, persisted.output_file_asset_id)
        intent = await session.scalar(
            select(StorageWriteIntent).where(
                StorageWriteIntent.transformation_id == transformation.id
            )
        )
        assert output_asset is not None
        assert output_asset.original_extension == ".xlsx"
        assert output_asset.sha256 == hashlib.sha256(previous_output).hexdigest()
        assert operation.status == ProcessingOperationStatus.COMPLETED
        assert intent is not None
        assert intent.state == StorageWriteIntentState.PUBLISHED
        assert source_after.sha256 == hashlib.sha256(source_content).hexdigest()

    downloaded_source = tmp_path / "verified-source.csv"
    await storage.copy_to(source_key, downloaded_source)
    assert downloaded_source.read_bytes() == source_content
    downloaded_output = tmp_path / "verified-output.xlsx"
    assert output_asset.storage_key is not None
    await storage.copy_to(output_asset.storage_key, downloaded_output)
    assert downloaded_output.read_bytes() == previous_output
    workbook = load_workbook(BytesIO(downloaded_output.read_bytes()), data_only=False)
    worksheet = workbook.active
    assert worksheet is not None
    assert worksheet["A1"].value == "name"
    assert worksheet["A2"].value == "alpha"
    workbook.close()
