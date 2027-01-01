from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.workspace import Workspace
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import XlsxExtraction, XlsxExtractionWorksheet
from backend.app.services.file_deletion import request_file_deletion
from backend.app.services.file_purge import FilePurgeLeaseLostError, purge_file_asset
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest.mark.asyncio
async def test_delete_tombstones_source_and_generated_output_once(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
        }
    )
    storage = LocalStorageBackend(settings.storage_local_path)
    workspace = Workspace(name=f"Purge Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Purge Project {uuid4()}")
    project.id = uuid4()
    source_id = uuid4()
    ai_anchor_asset_id = uuid4()
    ai_analysis_operation_id = uuid4()
    ai_analysis_id = uuid4()
    source_key = str(uuid4())
    transformation_id = uuid4()
    output_key = str(transformation_id)
    source_path = tmp_path / "source.xlsx"
    output_path = tmp_path / "output.csv"
    source_path.write_bytes(b"workbook payload")
    output_path.write_bytes(b"csv payload")
    await storage.store(source_path, source_key)
    await storage.store(output_path, output_key)
    source = FileAsset(
        id=source_id,
        project=project,
        original_filename="workbook.xlsx",
        original_extension=".xlsx",
        declared_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=12,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    ai_anchor_asset = FileAsset(
        id=ai_anchor_asset_id,
        project=project,
        original_filename="ai-anchor.txt",
        original_extension=".txt",
        declared_media_type="text/plain",
        size_bytes=1,
        sha256="c" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        status=FileAssetStatus.AVAILABLE,
    )
    source_operation = ProcessingOperation(
        file_asset_id=source_id,
        operation_type=ProcessingOperationType.XLSX_EXTRACTION,
        status=ProcessingOperationStatus.COMPLETED,
        operation_key="extraction-key",
    )
    txt_operation = ProcessingOperation(
        file_asset_id=source_id,
        operation_type=ProcessingOperationType.TXT_EXTRACTION,
        status=ProcessingOperationStatus.COMPLETED,
        operation_key="txt-extraction-key",
    )
    transformation_operation = ProcessingOperation(
        id=uuid4(),
        file_asset_id=source_id,
        operation_type=ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
        status=ProcessingOperationStatus.PENDING,
        operation_key="transformation-key",
    )
    ai_analysis_operation = ProcessingOperation(
        id=ai_analysis_operation_id,
        file_asset_id=ai_anchor_asset_id,
        operation_type=ProcessingOperationType.AI_ANALYSIS,
        status=ProcessingOperationStatus.COMPLETED,
        operation_key=f"ai-purge-test-{uuid4()}",
    )
    ai_analysis = AIAnalysis(
        id=ai_analysis_id,
        project_id=project.id,
        processing_operation_id=ai_analysis_operation_id,
        analysis_type="project_intelligence",
        idempotency_key=f"ai-purge-test-{uuid4()}",
        request_fingerprint="d" * 64,
        sources=[
            {
                "file_id": str(source_id),
                "filename": "workbook.xlsx",
                "sha256": "a" * 64,
                "ordinal": 0,
            },
            {
                "file_id": str(ai_anchor_asset_id),
                "filename": "ai-anchor.txt",
                "sha256": "c" * 64,
                "ordinal": 1,
            },
        ],
        context_sha256="e" * 64,
        provider="mock",
        model="deterministic-test-provider",
        result={
            "analysis_type": "project_intelligence",
            "summary": "The completed analysis must be revoked.",
            "findings": [
                {
                    "title": "Selected workbook",
                    "details": "The source was part of the selected project evidence.",
                    "classification": "observed_fact",
                    "confidence": 1.0,
                    "evidence": [{"source_file_id": str(source_id), "label": "Workbook metadata"}],
                }
            ],
            "recommendations": [],
            "limitations": [],
        },
        usage={"input_tokens": 10, "output_tokens": 10},
    )
    xlsx_extraction = XlsxExtraction(
        file_asset=source,
        title="Sensitive workbook title",
        date_system="1900",
    )
    worksheet = XlsxExtractionWorksheet(
        id=uuid4(),
        extraction=xlsx_extraction,
        ordinal=0,
        name="Sensitive worksheet name",
        visibility="visible",
    )
    output = FileAsset(
        id=uuid4(),
        project=project,
        original_filename="workbook-sheet.csv",
        original_extension=".csv",
        declared_media_type="text/csv",
        size_bytes=8,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=str(transformation_id),
        status=FileAssetStatus.AVAILABLE,
    )
    transformation = XlsxCsvTransformation(
        id=transformation_id,
        project=project,
        source_file_asset=source,
        worksheet=worksheet,
        processing_operation=transformation_operation,
        idempotency_key="transform-request",
        output_file_asset=output,
    )
    source_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=source_key,
        file_asset=source,
        state=StorageWriteIntentState.PUBLISHED,
    )
    output_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=str(transformation_id),
        file_asset=output,
        transformation=transformation,
        state=StorageWriteIntentState.PUBLISHED,
    )
    db_session.add_all(
        [
            workspace,
            project,
            source,
            ai_anchor_asset,
            source_operation,
            txt_operation,
            transformation_operation,
            ai_analysis_operation,
            xlsx_extraction,
            worksheet,
            output,
            transformation,
            source_intent,
            output_intent,
        ]
    )
    await db_session.flush()
    txt_extraction = TxtExtraction(
        file_asset_id=source_id,
        processing_operation_id=txt_operation.id,
        source_sha256="e" * 64,
        encoding="utf-8",
        line_count=1,
        character_count=1,
        lines=[TxtExtractionLine(sequence_number=1, text="purge me")],
    )
    db_session.add(txt_extraction)
    await db_session.flush()
    db_session.add(ai_analysis)
    await db_session.flush()
    xlsx_extraction_id = xlsx_extraction.id
    txt_extraction_id = txt_extraction.id
    source_intent_id = source_intent.id
    output_intent_id = output_intent.id
    await db_session.commit()

    purge = await request_file_deletion(db_session, source_id, actor_user_id=uuid4())
    purge_id = purge.id
    purge.status = ProcessingOperationStatus.PROCESSING
    purge.attempt_count = 1
    purge.lease_generation = 1
    purge.lease_owner = "purge-test-worker"
    lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    purge.lease_expires_at = lease_expires_at
    await db_session.commit()

    repeated = await request_file_deletion(db_session, source_id, actor_user_id=uuid4())
    assert repeated.id == purge_id
    await db_session.commit()

    claim = ProcessingClaim(
        operation_id=purge_id,
        file_asset_id=source_id,
        operation_type=ProcessingOperationType.FILE_PURGE.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="purge-test-worker",
        lease_expires_at=lease_expires_at,
    )
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    await purge_file_asset(claim, session_factory, settings)

    persisted_ai_analysis = await db_session.get(AIAnalysis, ai_analysis_id)
    persisted_ai_operation = await db_session.get(
        ProcessingOperation,
        ai_analysis_operation_id,
    )
    assert persisted_ai_analysis is not None
    assert persisted_ai_operation is not None
    await db_session.refresh(persisted_ai_analysis)
    await db_session.refresh(persisted_ai_operation)
    assert persisted_ai_analysis.result is None
    assert persisted_ai_analysis.provider is None
    assert persisted_ai_analysis.context_sha256 is None
    assert [source["file_id"] for source in persisted_ai_analysis.sources] == [
        str(ai_anchor_asset_id)
    ]
    assert persisted_ai_operation.status == ProcessingOperationStatus.CANCELLED
    assert persisted_ai_operation.lease_generation == 1
    assert persisted_ai_operation.last_error_code == "AI_SOURCE_REMOVED"

    persisted_source = await db_session.get(FileAsset, source_id)
    persisted_output = await db_session.get(FileAsset, output.id)
    assert persisted_source is not None
    assert persisted_output is not None
    assert persisted_source.status == FileAssetStatus.DELETED
    assert persisted_output.status == FileAssetStatus.DELETED
    assert persisted_source.deletion_operation_id == purge_id
    assert persisted_output.deletion_operation_id == purge_id
    assert persisted_source.original_filename is None
    assert persisted_source.sha256 is None
    assert persisted_source.storage_key is None
    assert persisted_source.size_bytes == 0
    assert persisted_output.original_filename is None
    assert persisted_output.storage_key is None
    assert not await storage.exists(source_key)
    assert not await storage.exists(output_key)
    retained_transformation = await db_session.get(XlsxCsvTransformation, transformation_id)
    assert retained_transformation is not None
    await db_session.refresh(retained_transformation)
    assert retained_transformation.worksheet_id is None
    assert retained_transformation.idempotency_key is None
    assert (
        await db_session.scalar(
            select(XlsxExtraction.id).where(XlsxExtraction.id == xlsx_extraction_id)
        )
        is None
    )
    assert (
        await db_session.scalar(
            select(TxtExtraction.id).where(TxtExtraction.id == txt_extraction_id)
        )
        is None
    )
    assert (
        await db_session.scalar(
            select(StorageWriteIntent.id).where(StorageWriteIntent.id == source_intent_id)
        )
        is None
    )
    assert (
        await db_session.scalar(
            select(StorageWriteIntent.id).where(StorageWriteIntent.id == output_intent_id)
        )
        is None
    )


@pytest.mark.asyncio
async def test_purge_retries_partial_delete_and_rejects_stale_lease(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
        }
    )
    storage_key = str(uuid4())
    source_path = tmp_path / "source.pdf"
    source_path.write_bytes(b"purge lifecycle data")
    storage = LocalStorageBackend(settings.storage_local_path)
    await storage.store(source_path, storage_key)

    workspace = Workspace(name=f"Purge Retry Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Purge Retry Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="report.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=source_path.stat().st_size,
        sha256="c" * 64,
        storage_backend="local",
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    page_id = uuid4()
    extraction = PdfExtraction(
        file_asset=asset,
        title="Sensitive title",
        page_count=1,
        pages=[
            PdfExtractionPage(
                id=page_id,
                page_number=1,
                text="Sensitive extracted content",
            )
        ],
    )
    storage_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=storage_key,
        file_asset=asset,
        state=StorageWriteIntentState.PUBLISHED,
    )
    db_session.add_all([workspace, project, asset, extraction, storage_intent])
    await db_session.flush()
    asset_id = asset.id
    intent_id = storage_intent.id
    extraction_id = extraction.id
    await db_session.commit()

    purge = await request_file_deletion(db_session, asset_id, actor_user_id=uuid4())
    purge_id = purge.id
    purge.status = ProcessingOperationStatus.PROCESSING
    purge.attempt_count = 1
    purge.lease_generation = 1
    purge.lease_owner = "purge-test-worker"
    purge.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    expired_claim = ProcessingClaim(
        operation_id=purge_id,
        file_asset_id=asset_id,
        operation_type=ProcessingOperationType.FILE_PURGE.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="purge-test-worker",
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )

    with pytest.raises(FilePurgeLeaseLostError):
        await purge_file_asset(expired_claim, session_factory, settings)
    assert await storage.exists(storage_key)

    lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    stored_purge = await db_session.get(ProcessingOperation, purge_id)
    assert stored_purge is not None
    stored_purge.lease_expires_at = lease_expires_at
    await db_session.commit()
    current_claim = ProcessingClaim(
        operation_id=purge_id,
        file_asset_id=asset_id,
        operation_type=ProcessingOperationType.FILE_PURGE.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="purge-test-worker",
        lease_expires_at=lease_expires_at,
    )

    original_delete = LocalStorageBackend._delete_sync
    failed_after_physical_delete = False

    def delete_then_fail_once(backend: LocalStorageBackend, key: str) -> None:
        nonlocal failed_after_physical_delete
        original_delete(backend, key)
        if key == storage_key and not failed_after_physical_delete:
            failed_after_physical_delete = True
            raise RuntimeError("Injected post-delete database boundary failure.")

    monkeypatch.setattr(LocalStorageBackend, "_delete_sync", delete_then_fail_once)
    with pytest.raises(RuntimeError, match="post-delete database boundary"):
        await purge_file_asset(current_claim, session_factory, settings)

    assert not await storage.exists(storage_key)
    pending_intent = await db_session.get(StorageWriteIntent, intent_id)
    assert pending_intent is not None
    await db_session.refresh(pending_intent)
    assert pending_intent.state == StorageWriteIntentState.PURGE_PENDING

    await purge_file_asset(current_claim, session_factory, settings)

    completed = await db_session.get(ProcessingOperation, purge_id)
    retained_asset = await db_session.get(FileAsset, asset_id)
    assert completed is not None
    await db_session.refresh(completed)
    assert completed.status == ProcessingOperationStatus.COMPLETED
    assert retained_asset is not None
    await db_session.refresh(retained_asset)
    assert retained_asset.status == FileAssetStatus.DELETED
    assert retained_asset.original_filename is None
    assert (
        await db_session.scalar(select(PdfExtraction.id).where(PdfExtraction.id == extraction_id))
        is None
    )
    assert (
        await db_session.scalar(select(PdfExtractionPage.id).where(PdfExtractionPage.id == page_id))
        is None
    )
    assert (
        await db_session.scalar(
            select(StorageWriteIntent.id).where(StorageWriteIntent.id == intent_id)
        )
        is None
    )
