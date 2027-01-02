import asyncio
import json
import sys
import threading
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.services import (
    docx_asset_extraction,
    docx_extraction,
    pdf_asset_extraction,
    pdf_extraction,
)
from backend.app.services import processing_operation_executor as executor_module
from backend.app.services.csv_extraction import (
    CsvExtractionResult,
    CsvMalformedError,
    CsvParserAdmissionClosedError,
    CsvParserOverloadedError,
    CsvProcessingInfrastructureError,
    CsvResourceLimitError,
    CsvUnsupportedEncodingError,
)
from backend.app.services.csv_json_transformer import (
    CSV_TO_JSON_TRANSFORMATION_ID,
    CsvJsonTransformationResult,
)
from backend.app.services.docx_extraction import (
    DocxCoreProperties,
    DocxExtractionBlock,
    DocxExtractionResult,
    DocxProcessingInfrastructureError,
    DocxResourceLimitError,
    InvalidDocxError,
    UnsupportedDocxError,
)
from backend.app.services.json_csv_transformer import (
    JSON_TO_CSV_TRANSFORMATION_ID,
    JsonCsvMalformedInputError,
    JsonCsvResourceLimitError,
    JsonCsvTransformationResult,
)
from backend.app.services.pdf_asset_extraction import FileAssetNotFoundError
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    PdfExtractionResult,
    PdfMetadata,
    PdfPageText,
    PdfProcessingInfrastructureError,
    PdfResourceLimitError,
    UnsupportedDocumentFormatError,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionLeaseLostError,
)
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingOperationExecutor,
)
from backend.app.services.processing_operation_failure import (
    ProcessingFailureDisposition,
    ProcessingFailureLeaseLostError,
    ProcessingFailureResult,
    _validate_failure_input,
)
from backend.app.services.processing_operation_lease import ProcessingLeaseLostError
from backend.app.services.reconstruction_generation import ReconstructionSourceRejectedError
from backend.app.services.reconstruction_validation import (
    ReconstructionValidationIncompleteError,
    ReconstructionValidationInputError,
    ReconstructionValidationUnavailableError,
)
from backend.app.services.registered_transformation import RegisteredTransformationResult
from backend.app.services.transformation_adapters import (
    TransformationAdapterError,
    TransformationAdapterResourceLimitError,
)
from backend.app.services.transformation_engine import (
    TransformationExecutionResult,
    TransformationFormat,
    UnsupportedTransformationError,
)
from backend.app.services.txt_extraction import TxtUnsupportedEncodingError
from backend.app.services.xlsx_csv_transformer import (
    XlsxCsvTransformationIntegrityError,
    XlsxCsvTransformationResourceLimitError,
    XlsxCsvTransformationResult,
)
from backend.app.services.xlsx_extraction import (
    InvalidXlsxError,
    UnsupportedXlsxError,
    XlsxParserOverloadedError,
    XlsxProcessingInfrastructureError,
    XlsxResourceLimitError,
)
from sqlalchemy.ext.asyncio import AsyncSession


class SessionContext(AbstractAsyncContextManager[AsyncMock]):
    def __init__(self) -> None:
        self.session = AsyncMock()

    async def __aenter__(self) -> AsyncMock:
        return self.session

    async def __aexit__(self, exc_type, exc_value, traceback) -> bool:
        return False


def build_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        processing_worker_lease_seconds=60,
        processing_worker_lease_renewal_seconds=30,
    )


def build_claim() -> ProcessingClaim:
    return ProcessingClaim(
        operation_id=uuid4(),
        file_asset_id=uuid4(),
        operation_type="pdf_extraction",
        attempt_count=1,
        lease_generation=2,
        lease_owner="processing-worker",
        lease_expires_at=datetime.now(UTC),
    )


def build_docx_claim() -> ProcessingClaim:
    return replace(build_claim(), operation_type=ProcessingOperationType.DOCX_EXTRACTION.value)


def build_xlsx_csv_claim() -> ProcessingClaim:
    return replace(
        build_claim(),
        operation_type=ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value,
    )


def build_result() -> PdfExtractionResult:
    return PdfExtractionResult(
        metadata=PdfMetadata(
            title="Test PDF",
            author=None,
            subject=None,
            creator=None,
            producer=None,
        ),
        page_count=1,
        pages=(PdfPageText(page_number=1, text="test content"),),
    )


def build_docx_result() -> DocxExtractionResult:
    return DocxExtractionResult(
        properties=DocxCoreProperties(
            title="Test DOCX",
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
                text="test content",
            ),
        ),
    )


def build_executor() -> tuple[ProcessingOperationExecutor, Mock, list[AsyncMock]]:
    sessions: list[AsyncMock] = []

    def create_session_context() -> SessionContext:
        context = SessionContext()
        sessions.append(context.session)
        return context

    session_factory = Mock(side_effect=create_session_context)
    return ProcessingOperationExecutor(session_factory, build_settings()), session_factory, sessions


def build_transformation_executor(
    transformation_identifier: str | None,
) -> tuple[ProcessingOperationExecutor, Mock, list[AsyncMock]]:
    sessions: list[AsyncMock] = []

    def create_session_context() -> SessionContext:
        context = SessionContext()
        context.session.begin = Mock(return_value=SessionContext())
        context.session.in_transaction.return_value = False
        context.session.scalar.return_value = transformation_identifier
        sessions.append(context.session)
        return context

    session_factory = Mock(side_effect=create_session_context)
    executor = ProcessingOperationExecutor(session_factory, build_settings())
    return executor, session_factory, sessions


def build_executor_with_blocking_parser(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[
    ProcessingOperationExecutor,
    asyncio.Event,
    threading.Event,
    threading.Event,
    list[Path],
    list[bool],
]:
    parser_started = asyncio.Event()
    parser_release = threading.Event()
    parser_finished = threading.Event()
    parser_paths: list[Path] = []
    parser_file_checks: list[bool] = []
    loop = asyncio.get_running_loop()

    def blocking_parser(path: Path, **_limits: object) -> PdfExtractionResult:
        parser_paths.append(path)
        parser_file_checks.append(path.is_file())
        loop.call_soon_threadsafe(parser_started.set)
        if not parser_release.wait(timeout=5):
            raise TimeoutError("The test did not release the PDF parser thread.")
        parser_file_checks.append(path.is_file())
        parser_finished.set()
        return build_result()

    class TestStorage:
        async def copy_to(self, _storage_key: str, destination: Path) -> None:
            destination.write_bytes(b"test PDF bytes")

    asset = SimpleNamespace(
        status=FileAssetStatus.AVAILABLE,
        storage_backend="local",
        storage_key="test.pdf",
    )
    session_context = SessionContext()
    session_context.session.begin = Mock(return_value=AsyncMock())
    session_context.session.scalar.return_value = asset
    session_factory = Mock(return_value=session_context)

    monkeypatch.setattr(
        pdf_asset_extraction,
        "create_storage_backend_for",
        Mock(return_value=TestStorage()),
    )
    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocking_parser)

    return (
        ProcessingOperationExecutor(session_factory, build_settings()),
        parser_started,
        parser_release,
        parser_finished,
        parser_paths,
        parser_file_checks,
    )


@pytest.mark.asyncio
async def test_csv_operation_dispatches_csv_extractor_and_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = replace(build_claim(), operation_type=ProcessingOperationType.CSV_EXTRACTION.value)
    extraction_result = CsvExtractionResult(
        encoding="utf-8",
        delimiter=",",
        rows=(("value",),),
        row_count=1,
        column_count=1,
    )
    extract = AsyncMock(return_value=extraction_result)
    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module, "extract_file_asset_csv", extract)
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, sessions = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    assert result.operation_id == claim.operation_id
    extract.assert_awaited_once_with(sessions[0], claim.file_asset_id, executor._settings)
    assert sessions[0] is not sessions[1]
    complete.assert_awaited_once_with(sessions[1], claim, extraction_result)
    transition.assert_not_awaited()


@pytest.mark.asyncio
async def test_txt_operation_dispatches_txt_extractor_and_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = replace(build_claim(), operation_type=ProcessingOperationType.TXT_EXTRACTION.value)
    extraction_result = object()
    extract = AsyncMock(return_value=extraction_result)
    complete = AsyncMock()
    monkeypatch.setattr(executor_module, "extract_file_asset_txt", extract)
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    executor, _, sessions = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    extract.assert_awaited_once_with(sessions[0], claim.file_asset_id, executor._settings)
    complete.assert_awaited_once_with(sessions[1], claim, extraction_result)


@pytest.mark.asyncio
async def test_txt_extraction_failure_is_classified_and_reported_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = replace(build_claim(), operation_type=ProcessingOperationType.TXT_EXTRACTION.value)
    extract = AsyncMock(side_effect=TxtUnsupportedEncodingError("private source details"))
    transition = AsyncMock(
        return_value=ProcessingFailureResult(
            status=ProcessingOperationStatus.FAILED,
            next_attempt_at=None,
        )
    )
    monkeypatch.setattr(executor_module, "extract_file_asset_txt", extract)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, sessions = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.FAILED
    extract.assert_awaited_once_with(sessions[0], claim.file_asset_id, executor._settings)
    assert transition.await_args.kwargs["disposition"] == ProcessingFailureDisposition.PERMANENT
    assert transition.await_args.kwargs["error_code"] == "TXT_UNSUPPORTED_ENCODING"
    assert "private source details" not in transition.await_args.kwargs["error_message"]


@pytest.mark.asyncio
async def test_file_purge_operation_dispatches_purge_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = replace(build_claim(), operation_type=ProcessingOperationType.FILE_PURGE.value)
    purge = AsyncMock()
    monkeypatch.setattr(executor_module, "purge_file_asset", purge)
    executor, session_factory, _ = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    assert result.operation_id == claim.operation_id
    purge.assert_awaited_once_with(claim, session_factory, executor._settings)


@pytest.mark.asyncio
async def test_successful_execution_extracts_then_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_claim()
    extraction_result = build_result()
    extract = AsyncMock(return_value=extraction_result)
    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module, "extract_file_asset_pdf", extract)
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, session_factory, sessions = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    assert result.operation_id == claim.operation_id
    extract.assert_awaited_once_with(
        sessions[0],
        claim.file_asset_id,
        executor._settings,
    )
    complete.assert_awaited_once_with(
        sessions[1],
        claim,
        extraction_result,
    )
    transition.assert_not_awaited()


@pytest.mark.asyncio
async def test_docx_parser_process_keeps_worker_lease_renewal_responsive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    claim = build_docx_claim()
    parser_marker = tmp_path / "docx-parser-child.json"
    renewal_observed = asyncio.Event()
    parser_result = json.dumps({"status": "complete", "result": asdict(build_docx_result())})
    parser_script = (
        "import sys,time; from pathlib import Path; "
        "marker,source,result,payload=sys.argv[1:]; "
        "Path(marker).write_text('started:' + str(Path(source).is_file())); "
        "time.sleep(0.3); Path(result).write_text(payload); "
        "Path(marker).write_text('finished:' + str(Path(source).is_file()))"
    )

    def parser_command(_module: str, _entrypoint: str, arguments: list[str]) -> list[str]:
        return [
            sys.executable,
            "-c",
            parser_script,
            str(parser_marker),
            arguments[0],
            arguments[1],
            parser_result,
        ]

    class TestStorage:
        async def copy_to(self, _storage_key: str, destination: Path) -> None:
            destination.write_bytes(b"parser fixture")

    asset = SimpleNamespace(
        status=FileAssetStatus.AVAILABLE,
        storage_backend="local",
        storage_key="test.docx",
    )
    session_context = SessionContext()
    session_context.session.begin = Mock(return_value=AsyncMock())
    session_context.session.scalar.return_value = asset
    session_factory = Mock(return_value=session_context)
    settings = build_settings().model_copy(update={"processing_worker_lease_renewal_seconds": 0.01})

    async def observe_renewal(
        _session: AsyncSession,
        _claim: ProcessingClaim,
        *,
        lease_seconds: int,
    ) -> None:
        assert lease_seconds == settings.processing_worker_lease_seconds
        renewal_observed.set()

    monkeypatch.setattr(
        docx_asset_extraction,
        "create_storage_backend_for",
        Mock(return_value=TestStorage()),
    )
    monkeypatch.setattr(docx_extraction, "build_parser_command", parser_command)
    monkeypatch.setattr(executor_module, "renew_processing_lease", observe_renewal)
    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor = ProcessingOperationExecutor(session_factory, settings)
    execution = asyncio.create_task(executor.process_claim(claim))

    for _ in range(100):
        if parser_marker.exists():
            break
        await asyncio.sleep(0.01)
    assert parser_marker.read_text(encoding="utf-8") == "started:True"
    await asyncio.wait_for(renewal_observed.wait(), timeout=1)
    assert parser_marker.read_text(encoding="utf-8") == "started:True"

    result = await execution

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    assert parser_marker.read_text(encoding="utf-8") == "finished:True"
    complete.assert_awaited_once()
    transition.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            UnsupportedDocxError("sensitive document detail"),
            ProcessingFailureDisposition.PERMANENT,
            "DOCX_UNSUPPORTED_FORMAT",
        ),
        (
            InvalidDocxError("sensitive document detail"),
            ProcessingFailureDisposition.PERMANENT,
            "DOCX_INVALID",
        ),
        (
            DocxResourceLimitError("DOCX_OUTPUT_LIMIT_EXCEEDED", "private text"),
            ProcessingFailureDisposition.PERMANENT,
            "DOCX_OUTPUT_LIMIT_EXCEEDED",
        ),
        (
            DocxProcessingInfrastructureError("private runtime detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "DOCX_PROCESSING_INFRASTRUCTURE_ERROR",
        ),
    ],
)
def test_docx_failure_classification_uses_safe_stable_codes(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, public_message = executor_module._classify_failure(
        error,
        ProcessingOperationType.DOCX_EXTRACTION,
    )

    assert actual_disposition == disposition
    assert actual_code == error_code
    assert str(error) not in public_message


@pytest.mark.parametrize(
    ("operation_type", "error", "disposition", "error_code"),
    [
        (
            ProcessingOperationType.RECONSTRUCTION_GENERATION,
            # The name of an uploaded file can be long, and can look like a credential.
            ReconstructionSourceRejectedError(
                "GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED", "password=" + "x" * 900
            ),
            ProcessingFailureDisposition.PERMANENT,
            "GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED",
        ),
        (
            ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            ReconstructionValidationInputError("too large"),
            ProcessingFailureDisposition.PERMANENT,
            "GENERATED_VALIDATION_INPUT_INVALID",
        ),
        (
            ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            ReconstructionValidationUnavailableError("no broker"),
            ProcessingFailureDisposition.RETRYABLE,
            "GENERATED_VALIDATION_BROKER_UNAVAILABLE",
        ),
        (
            ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            ReconstructionValidationIncompleteError("timed out"),
            ProcessingFailureDisposition.RETRYABLE,
            "GENERATED_VALIDATION_INCOMPLETE",
        ),
    ],
)
def test_reconstruction_failures_name_their_cause_and_retry_only_if_that_can_help(
    operation_type: ProcessingOperationType,
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, message = executor_module._classify_failure(
        error, operation_type
    )

    assert (actual_disposition, actual_code) == (disposition, error_code)
    assert _validate_failure_input(
        disposition=actual_disposition,
        error_code=actual_code,
        error_message=message,
        max_attempts=8,
    ) == (error_code, message)


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            XlsxParserOverloadedError("internal capacity detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_PARSER_OVERLOADED",
        ),
        (
            XlsxProcessingInfrastructureError("private runtime detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_PROCESSING_INFRASTRUCTURE_ERROR",
        ),
        (
            XlsxResourceLimitError("XLSX_OUTPUT_LIMIT_EXCEEDED", "private workbook data"),
            ProcessingFailureDisposition.PERMANENT,
            "XLSX_OUTPUT_LIMIT_EXCEEDED",
        ),
        (
            UnsupportedXlsxError("private filename"),
            ProcessingFailureDisposition.PERMANENT,
            "XLSX_UNSUPPORTED_FORMAT",
        ),
        (
            InvalidXlsxError("filesystem path must not be public"),
            ProcessingFailureDisposition.PERMANENT,
            "XLSX_INVALID",
        ),
        (
            RuntimeError("transient object-store failure"),
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_EXTRACTION_FAILED",
        ),
    ],
)
def test_xlsx_failure_classification_uses_safe_stable_codes(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, public_message = executor_module._classify_failure(
        error,
        ProcessingOperationType.XLSX_EXTRACTION,
    )

    assert actual_disposition == disposition
    assert actual_code == error_code
    assert str(error) not in public_message


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            CsvParserOverloadedError("internal capacity detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "CSV_PARSER_OVERLOADED",
        ),
        (
            CsvParserAdmissionClosedError("internal shutdown detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "CSV_PARSER_OVERLOADED",
        ),
        (
            CsvProcessingInfrastructureError("private sandbox detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "CSV_PROCESSING_INFRASTRUCTURE_ERROR",
        ),
        (
            CsvUnsupportedEncodingError("private encoding detail"),
            ProcessingFailureDisposition.PERMANENT,
            "CSV_UNSUPPORTED_ENCODING",
        ),
        (
            CsvMalformedError("sensitive malformed input"),
            ProcessingFailureDisposition.PERMANENT,
            "CSV_MALFORMED",
        ),
        (
            CsvResourceLimitError("CSV_ROW_LIMIT_EXCEEDED", "private row count"),
            ProcessingFailureDisposition.PERMANENT,
            "CSV_ROW_LIMIT_EXCEEDED",
        ),
        (
            RuntimeError("private object-storage detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "CSV_EXTRACTION_FAILED",
        ),
    ],
)
def test_csv_failure_classification_uses_safe_stable_codes(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, public_message = executor_module._classify_failure(
        error,
        ProcessingOperationType.CSV_EXTRACTION,
    )

    assert actual_disposition == disposition
    assert actual_code == error_code
    assert str(error) not in public_message


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            JsonCsvResourceLimitError("private output details"),
            ProcessingFailureDisposition.PERMANENT,
            "JSON_CSV_RESOURCE_LIMIT_EXCEEDED",
        ),
        (
            JsonCsvMalformedInputError("private malformed data"),
            ProcessingFailureDisposition.PERMANENT,
            "JSON_CSV_MALFORMED",
        ),
    ],
)
def test_json_csv_failure_classification_uses_safe_stable_codes(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, public_message = executor_module._classify_failure(
        error,
        ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
    )

    assert actual_disposition == disposition
    assert actual_code == error_code
    assert str(error) not in public_message


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            TransformationAdapterResourceLimitError("private resource details"),
            ProcessingFailureDisposition.PERMANENT,
            "TRANSFORMATION_RESOURCE_LIMIT_EXCEEDED",
        ),
        (
            TransformationAdapterError("private malformed details"),
            ProcessingFailureDisposition.PERMANENT,
            "TRANSFORMATION_MALFORMED_INPUT",
        ),
        (
            UnsupportedTransformationError("private unsupported details"),
            ProcessingFailureDisposition.PERMANENT,
            "TRANSFORMATION_UNSUPPORTED",
        ),
        (
            XlsxCsvTransformationResourceLimitError("private output details"),
            ProcessingFailureDisposition.PERMANENT,
            "XLSX_CSV_OUTPUT_LIMIT_EXCEEDED",
        ),
        (
            XlsxCsvTransformationIntegrityError("private worksheet details"),
            ProcessingFailureDisposition.INTEGRITY,
            "XLSX_CSV_TRANSFORMATION_INTEGRITY_ERROR",
        ),
        (
            RuntimeError("private storage details"),
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_CSV_TRANSFORMATION_FAILED",
        ),
    ],
)
def test_xlsx_csv_failure_classification_uses_safe_stable_codes(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_code, public_message = executor_module._classify_failure(
        error,
        ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
    )

    assert actual_disposition == disposition
    assert actual_code == error_code
    assert str(error) not in public_message


@pytest.mark.asyncio
async def test_xlsx_csv_transformation_uses_shared_worker_and_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_xlsx_csv_claim()
    transform_result = XlsxCsvTransformationResult(uuid4(), b"a,b\r\n")
    transform = AsyncMock(return_value=transform_result)
    complete_transformation = AsyncMock()
    complete_extraction = AsyncMock()
    monkeypatch.setattr(executor_module, "transform_persisted_xlsx_worksheet", transform)
    monkeypatch.setattr(
        executor_module,
        "complete_xlsx_csv_transformation",
        complete_transformation,
    )
    monkeypatch.setattr(
        executor_module,
        "complete_processing_operation",
        complete_extraction,
    )
    executor, session_factory, sessions = build_transformation_executor(None)

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    transform.assert_awaited_once_with(
        sessions[0],
        claim,
        max_output_bytes=executor._settings.processing_xlsx_max_output_bytes,
        settings=executor._settings,
    )
    complete_transformation.assert_awaited_once_with(
        sessions[1],
        claim,
        transform_result,
        settings=executor._settings,
    )
    complete_extraction.assert_not_awaited()
    assert session_factory.call_count == 2


@pytest.mark.asyncio
async def test_registered_transformation_uses_shared_worker_and_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_xlsx_csv_claim()
    output = TransformationExecutionResult(
        transformation_id="csv-to-xlsx",
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.XLSX,
        content=b"xlsx-content",
        output_extension=".xlsx",
        output_media_type=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        size_bytes=12,
        sha256="0" * 64,
        provenance={"source_file_asset_id": str(claim.file_asset_id)},
    )
    transform_result = RegisteredTransformationResult(uuid4(), output)
    transform = AsyncMock(return_value=transform_result)
    complete_transformation = AsyncMock()
    monkeypatch.setattr(executor_module, "execute_registered_transformation", transform)
    monkeypatch.setattr(
        executor_module,
        "complete_xlsx_csv_transformation",
        complete_transformation,
    )
    executor, _, sessions = build_transformation_executor("csv-to-xlsx")

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    transform.assert_awaited_once_with(sessions[0], claim, settings=executor._settings)
    complete_transformation.assert_awaited_once_with(
        sessions[1],
        claim,
        transform_result,
        settings=executor._settings,
    )


@pytest.mark.asyncio
async def test_csv_json_transformation_uses_shared_worker_and_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_xlsx_csv_claim()
    content = b'[{"column":"value"}]\n'
    transform_result = CsvJsonTransformationResult(
        uuid4(),
        content,
        TransformationExecutionResult(
            transformation_id=CSV_TO_JSON_TRANSFORMATION_ID,
            source_format=TransformationFormat.CSV,
            target_format=TransformationFormat.JSON,
            content=content,
            output_extension=".json",
            output_media_type="application/json",
            size_bytes=len(content),
            sha256="0" * 64,
            provenance={"source_file_asset_id": str(claim.file_asset_id)},
        ),
    )
    transform = AsyncMock(return_value=transform_result)
    complete_transformation = AsyncMock()
    complete_extraction = AsyncMock()
    monkeypatch.setattr(executor_module, "transform_csv_file", transform)
    monkeypatch.setattr(
        executor_module,
        "complete_xlsx_csv_transformation",
        complete_transformation,
    )
    monkeypatch.setattr(
        executor_module,
        "complete_processing_operation",
        complete_extraction,
    )
    executor, session_factory, sessions = build_transformation_executor(
        CSV_TO_JSON_TRANSFORMATION_ID
    )

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    transform.assert_awaited_once_with(sessions[0], claim, settings=executor._settings)
    complete_transformation.assert_awaited_once_with(
        sessions[1],
        claim,
        transform_result,
        settings=executor._settings,
    )
    complete_extraction.assert_not_awaited()
    assert session_factory.call_count == 2


@pytest.mark.asyncio
async def test_json_csv_transformation_uses_shared_worker_and_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_xlsx_csv_claim()
    content = b"name,amount\nAda,17\n"
    transform_result = JsonCsvTransformationResult(
        uuid4(),
        content,
        TransformationExecutionResult(
            transformation_id=JSON_TO_CSV_TRANSFORMATION_ID,
            source_format=TransformationFormat.JSON,
            target_format=TransformationFormat.CSV,
            content=content,
            output_extension=".csv",
            output_media_type="text/csv",
            size_bytes=len(content),
            sha256="0" * 64,
            provenance={"source_file_asset_id": str(claim.file_asset_id)},
        ),
    )
    transform = AsyncMock(return_value=transform_result)
    complete_transformation = AsyncMock()
    complete_extraction = AsyncMock()
    monkeypatch.setattr(executor_module, "transform_json_file", transform)
    monkeypatch.setattr(
        executor_module,
        "complete_xlsx_csv_transformation",
        complete_transformation,
    )
    monkeypatch.setattr(
        executor_module,
        "complete_processing_operation",
        complete_extraction,
    )
    executor, session_factory, sessions = build_transformation_executor(
        JSON_TO_CSV_TRANSFORMATION_ID
    )

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED
    transform.assert_awaited_once_with(sessions[0], claim, settings=executor._settings)
    complete_transformation.assert_awaited_once_with(
        sessions[1],
        claim,
        transform_result,
        settings=executor._settings,
    )
    complete_extraction.assert_not_awaited()
    assert session_factory.call_count == 2


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            UnsupportedDocumentFormatError("document contents must not be stored"),
            ProcessingFailureDisposition.PERMANENT,
            "PDF_UNSUPPORTED_FORMAT",
        ),
        (
            InvalidPdfError("malformed PDF data"),
            ProcessingFailureDisposition.PERMANENT,
            "PDF_INVALID",
        ),
        (
            EncryptedPdfError("password=private-value"),
            ProcessingFailureDisposition.PERMANENT,
            "PDF_ENCRYPTED",
        ),
        (
            PdfResourceLimitError("PDF_PROCESSING_TIMEOUT", "untrusted input details"),
            ProcessingFailureDisposition.PERMANENT,
            "PDF_PROCESSING_TIMEOUT",
        ),
        (
            FileAssetNotFoundError("asset details must not be stored"),
            ProcessingFailureDisposition.INTEGRITY,
            "PDF_ASSET_INTEGRITY_ERROR",
        ),
        (
            RuntimeError("token=private-value; document contents"),
            ProcessingFailureDisposition.RETRYABLE,
            "PDF_EXTRACTION_FAILED",
        ),
        (
            PdfProcessingInfrastructureError("private process startup detail"),
            ProcessingFailureDisposition.RETRYABLE,
            "PDF_PROCESSING_INFRASTRUCTURE_ERROR",
        ),
    ],
)
@pytest.mark.asyncio
async def test_extraction_failure_uses_safe_classification(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    claim = build_claim()
    extract = AsyncMock(side_effect=error)
    transition = AsyncMock()
    failure_status = {
        ProcessingFailureDisposition.RETRYABLE: ProcessingOperationStatus.RETRY_WAIT,
        ProcessingFailureDisposition.PERMANENT: ProcessingOperationStatus.FAILED,
        ProcessingFailureDisposition.INTEGRITY: ProcessingOperationStatus.NEEDS_ATTENTION,
    }[disposition]
    transition.return_value = ProcessingFailureResult(
        status=failure_status,
        next_attempt_at=None,
    )
    monkeypatch.setattr(executor_module, "extract_file_asset_pdf", extract)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    monkeypatch.setattr(executor_module, "complete_processing_operation", AsyncMock())
    executor, session_factory, _ = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome(failure_status.value)
    _, transitioned_claim = transition.await_args.args
    assert transitioned_claim == claim
    assert transition.await_args.kwargs["disposition"] == disposition
    assert transition.await_args.kwargs["error_code"] == error_code
    assert "private-value" not in transition.await_args.kwargs["error_message"]
    assert "document contents" not in transition.await_args.kwargs["error_message"]
    assert session_factory.call_count == 2

    attempt_log = next(
        record
        for record in caplog.records
        if getattr(record, "event", None) == "processing_operation_attempt_failed"
    )
    assert attempt_log.operation_id == str(claim.operation_id)
    assert attempt_log.error_code == error_code
    assert attempt_log.exception_type == type(error).__name__
    assert attempt_log.exception_trace[0]["frames"]
    assert str(error) not in caplog.text


@pytest.mark.asyncio
async def test_lease_is_renewed_while_extraction_is_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep
    renewal_observed = asyncio.Event()
    extraction_release = asyncio.Event()
    claim = build_claim()

    async def extract(*_args) -> PdfExtractionResult:
        await extraction_release.wait()
        return build_result()

    extract_mock = AsyncMock(side_effect=extract)

    async def renew(_session, _claim, *, lease_seconds: int) -> datetime:
        assert lease_seconds == 60
        renewal_observed.set()
        return datetime.now(UTC)

    async def fast_sleep(_delay: float) -> None:
        await real_sleep(0)

    monkeypatch.setattr(executor_module.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(executor_module, "extract_file_asset_pdf", extract_mock)
    monkeypatch.setattr(executor_module, "renew_processing_lease", AsyncMock(side_effect=renew))
    monkeypatch.setattr(executor_module, "complete_processing_operation", AsyncMock())
    executor, _, _ = build_executor()

    execution = asyncio.create_task(executor.process_claim(claim))
    # Every await here is faked, so count event-loop turns: a wall-clock limit also expires
    # when the machine stalls, even though the lease was renewed.
    for _ in range(100):
        if renewal_observed.is_set():
            break
        await real_sleep(0)
    assert renewal_observed.is_set()
    assert not execution.done()
    extraction_release.set()

    result = await execution

    assert result.outcome == ProcessingExecutionOutcome.COMPLETED


@pytest.mark.asyncio
async def test_lease_loss_cancels_extraction_without_transitioning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep
    extraction_started = asyncio.Event()
    extraction_cancelled = asyncio.Event()
    claim = build_claim()

    async def extract(*_args) -> PdfExtractionResult:
        extraction_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            extraction_cancelled.set()

    async def renew(*_args, **_kwargs) -> datetime:
        raise ProcessingLeaseLostError("lease detail must not be persisted")

    async def fast_sleep(_delay: float) -> None:
        await real_sleep(0)

    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(executor_module, "extract_file_asset_pdf", AsyncMock(side_effect=extract))
    monkeypatch.setattr(executor_module, "renew_processing_lease", AsyncMock(side_effect=renew))
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, _ = build_executor()

    execution = asyncio.create_task(executor.process_claim(claim))
    await asyncio.wait_for(extraction_started.wait(), timeout=1)
    result = await asyncio.wait_for(execution, timeout=1)

    assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
    assert extraction_cancelled.is_set()
    complete.assert_not_awaited()
    transition.assert_not_awaited()


@pytest.mark.asyncio
async def test_lease_loss_waits_for_parser_before_temporary_file_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep
    lease_loss_observed = asyncio.Event()
    claim = build_claim()
    (
        executor,
        parser_started,
        parser_release,
        parser_finished,
        parser_paths,
        parser_file_checks,
    ) = build_executor_with_blocking_parser(monkeypatch)

    async def fast_sleep(_delay: float) -> None:
        await real_sleep(0)

    async def lose_lease(*_args, **_kwargs) -> datetime:
        await parser_started.wait()
        lease_loss_observed.set()
        raise ProcessingLeaseLostError("lease detail must not be persisted")

    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(
        executor_module,
        "renew_processing_lease",
        AsyncMock(side_effect=lose_lease),
    )
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)

    execution = asyncio.create_task(executor.process_claim(claim))
    try:
        await asyncio.wait_for(parser_started.wait(), timeout=1)
        await asyncio.wait_for(lease_loss_observed.wait(), timeout=1)
        await real_sleep(0.01)

        assert not execution.done()
        assert parser_paths[0].is_file()
        assert parser_paths[0].parent.is_dir()

        parser_release.set()
        result = await asyncio.wait_for(execution, timeout=1)

        assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
        assert parser_finished.is_set()
        assert parser_file_checks == [True, True]
        assert not parser_paths[0].exists()
        assert not parser_paths[0].parent.exists()
        complete.assert_not_awaited()
        transition.assert_not_awaited()
    finally:
        parser_release.set()
        if not execution.done():
            execution.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(execution, timeout=1)


@pytest.mark.asyncio
async def test_executor_cancellation_waits_for_parser_before_temporary_file_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep
    claim = build_claim()
    (
        executor,
        parser_started,
        parser_release,
        parser_finished,
        parser_paths,
        parser_file_checks,
    ) = build_executor_with_blocking_parser(monkeypatch)
    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)

    execution = asyncio.create_task(executor.process_claim(claim))
    try:
        await asyncio.wait_for(parser_started.wait(), timeout=1)
        execution.cancel()
        await real_sleep(0.01)

        assert not execution.done()
        assert parser_paths[0].is_file()
        assert parser_paths[0].parent.is_dir()

        parser_release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(execution, timeout=1)

        assert parser_finished.is_set()
        assert parser_file_checks == [True, True]
        assert not parser_paths[0].exists()
        assert not parser_paths[0].parent.exists()
        complete.assert_not_awaited()
        transition.assert_not_awaited()
    finally:
        parser_release.set()
        if not execution.done():
            execution.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(execution, timeout=1)


@pytest.mark.asyncio
async def test_cancelled_processing_caller_retains_real_input_directory_until_worker_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_claim()
    (
        executor,
        parser_started,
        parser_release,
        parser_finished,
        parser_paths,
        parser_file_checks,
    ) = build_executor_with_blocking_parser(monkeypatch)
    monkeypatch.setattr(pdf_extraction, "_PARSER_CANCELLATION_WAIT_SECONDS", 0.05)

    execution = asyncio.create_task(executor.process_claim(claim))
    try:
        await asyncio.wait_for(parser_started.wait(), timeout=1)
        actual_input = parser_paths[0]
        assert actual_input.is_file()
        assert actual_input.parent.is_dir()

        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(execution, timeout=1)

        assert not parser_finished.is_set()
        assert parser_file_checks == [True]
        assert actual_input.is_file()
        assert actual_input.parent.is_dir()

        parser_release.set()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
        assert parser_finished.is_set()
        assert parser_file_checks == [True, True]
        assert not actual_input.exists()
        assert not actual_input.parent.exists()
    finally:
        parser_release.set()
        if not execution.done():
            execution.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(execution, timeout=1)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_unexpected_renewal_task_exit_cancels_extraction(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    extraction_started = asyncio.Event()
    extraction_cancelled = asyncio.Event()
    claim = build_claim()

    async def extract(*_args) -> PdfExtractionResult:
        extraction_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            extraction_cancelled.set()

    async def fail_renewal_sleep(_delay: float) -> None:
        raise RuntimeError("unexpected renewal scheduler failure")

    complete = AsyncMock()
    transition = AsyncMock()
    monkeypatch.setattr(executor_module.asyncio, "sleep", fail_renewal_sleep)
    monkeypatch.setattr(executor_module, "extract_file_asset_pdf", AsyncMock(side_effect=extract))
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, _ = build_executor()

    execution = asyncio.create_task(executor.process_claim(claim))
    await asyncio.wait_for(extraction_started.wait(), timeout=1)
    result = await asyncio.wait_for(execution, timeout=1)

    assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
    assert extraction_cancelled.is_set()
    complete.assert_not_awaited()
    transition.assert_not_awaited()
    renewal_log = next(
        record
        for record in caplog.records
        if getattr(record, "event", None) == "processing_lease_renewal_failed"
    )
    assert renewal_log.operation_id == str(claim.operation_id)
    assert renewal_log.exception_type == "RuntimeError"


@pytest.mark.asyncio
async def test_completion_service_remains_final_lease_fence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_claim()
    monkeypatch.setattr(
        executor_module,
        "extract_file_asset_pdf",
        AsyncMock(return_value=build_result()),
    )
    complete = AsyncMock(side_effect=ProcessingCompletionLeaseLostError("lease lost"))
    transition = AsyncMock()
    monkeypatch.setattr(executor_module, "complete_processing_operation", complete)
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, _ = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
    transition.assert_not_awaited()


@pytest.mark.asyncio
async def test_failure_service_remains_final_lease_fence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = build_claim()
    monkeypatch.setattr(
        executor_module,
        "extract_file_asset_pdf",
        AsyncMock(side_effect=InvalidPdfError("invalid document")),
    )
    transition = AsyncMock(side_effect=ProcessingFailureLeaseLostError("lease lost"))
    monkeypatch.setattr(executor_module, "transition_processing_failure", transition)
    executor, _, _ = build_executor()

    result = await executor.process_claim(claim)

    assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
    assert transition.await_count == 1
