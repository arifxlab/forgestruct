import asyncio
import multiprocessing
import shutil
import threading
import time
from concurrent.futures import Future
from io import BytesIO
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import pytest
from backend.app.core.config import get_settings
from backend.app.services import pdf_extraction
from backend.app.services.file_format_detection import (
    DetectedFileFormat,
    detect_file_format,
)
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    PdfExtractionResult,
    PdfInputDirectory,
    PdfMetadata,
    PdfPageText,
    PdfParserAdmissionClosedError,
    PdfParserOverloadedError,
    PdfProcessingInfrastructureError,
    PdfResourceLimitError,
    UnsupportedDocumentFormatError,
    _run_pdf_process,
    extract_pdf,
)
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)


def create_pdf(path: Path) -> None:
    """Generate a small real PDF containing extractable text."""

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    writer.add_metadata(
        {
            "/Title": "ForgeStruct Test Document",
            "/Author": "ForgeStruct",
            "/Subject": "PDF extraction test",
        }
    )

    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )

    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): font,
                }
            )
        }
    )

    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 72 720 Td (Hello ForgeStruct PDF) Tj ET")

    page[NameObject("/Contents")] = writer._add_object(content)

    output = BytesIO()
    writer.write(output)
    path.write_bytes(output.getvalue())


def create_extraction_result() -> PdfExtractionResult:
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


def _blocked_pdf_child_entry(
    status_pipe: Connection,
    _source_path: str,
    _result_path: str,
    _max_input_bytes: int,
    _max_pages: int,
    _max_output_bytes: int,
    _max_memory_bytes: int,
    _cpu_limit_seconds: int,
    child_started: Any,
    release_child: Any,
) -> None:
    child_started.set()
    release_child.wait()
    status_pipe.close()


@pytest.mark.asyncio
async def test_extract_pdf_metadata_page_count_and_text(
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "document.pdf"
    create_pdf(pdf_path)

    result = await extract_pdf(pdf_path)

    assert result.page_count == 1
    assert result.metadata.title == "ForgeStruct Test Document"
    assert result.metadata.author == "ForgeStruct"
    assert result.metadata.subject == "PDF extraction test"
    assert len(result.pages) == 1
    assert result.pages[0].page_number == 1
    assert "Hello ForgeStruct PDF" in result.pages[0].text


@pytest.mark.asyncio
async def test_pdf_detection_ignores_filename_extension(
    tmp_path: Path,
) -> None:
    pdf_path = tmp_path / "document.bin"
    create_pdf(pdf_path)

    detection = detect_file_format(pdf_path)

    assert detection.file_format == DetectedFileFormat.PDF
    assert detection.media_type == "application/pdf"


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_non_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "document.pdf"
    path.write_text("This is not a PDF.", encoding="utf-8")

    with pytest.raises(UnsupportedDocumentFormatError):
        await extract_pdf(path)


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_malformed_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "malformed.pdf"
    path.write_bytes(b"%PDF-1.7\nnot a valid PDF document")

    with pytest.raises(InvalidPdfError):
        await extract_pdf(path)


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_missing_file(
    tmp_path: Path,
) -> None:
    with pytest.raises(InvalidPdfError):
        await extract_pdf(tmp_path / "missing.pdf")


@pytest.mark.asyncio
async def test_pdf_extraction_rejects_encrypted_pdf(
    tmp_path: Path,
) -> None:
    path = tmp_path / "encrypted.pdf"

    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt("test-password")

    output = BytesIO()
    writer.write(output)
    path.write_bytes(output.getvalue())

    with pytest.raises(EncryptedPdfError):
        await extract_pdf(path)


@pytest.mark.asyncio
async def test_pdf_extraction_enforces_input_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "oversized.pdf"
    create_pdf(path)
    settings = get_settings().model_copy(update={"processing_pdf_max_input_bytes": 1})

    with pytest.raises(PdfResourceLimitError) as error:
        await extract_pdf(path, settings)

    assert error.value.error_code == "PDF_INPUT_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_pdf_extraction_enforces_page_count_limit(tmp_path: Path) -> None:
    path = tmp_path / "too-many-pages.pdf"
    create_pdf(path)
    settings = get_settings().model_copy(update={"processing_pdf_max_pages": 0})

    with pytest.raises(PdfResourceLimitError) as error:
        await extract_pdf(path, settings)

    assert error.value.error_code == "PDF_PAGE_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_pdf_extraction_enforces_output_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "too-much-text.pdf"
    create_pdf(path)
    settings = get_settings().model_copy(update={"processing_pdf_max_output_bytes": 1})

    with pytest.raises(PdfResourceLimitError) as error:
        await extract_pdf(path, settings)

    assert error.value.error_code == "PDF_OUTPUT_LIMIT_EXCEEDED"


def test_pdf_process_timeout_terminates_child_without_waiting_for_a_sleep(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.alive = False
            self.terminated = False
            self.killed = False

        def start(self) -> None:
            self.alive = True

        def join(self, timeout: float | None = None) -> None:
            return None

        def is_alive(self) -> bool:
            return self.alive

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True
            self.alive = False

        def close(self) -> None:
            assert not self.alive

    real_pipe = multiprocessing.get_context("spawn").Pipe
    processes: list[FakeProcess] = []

    class FakeContext:
        def Pipe(self, *, duplex: bool) -> tuple[object, object]:
            return real_pipe(duplex=duplex)

        def Process(self, **_kwargs: object) -> FakeProcess:
            process = FakeProcess()
            processes.append(process)
            return process

    context = FakeContext()
    monkeypatch.setattr(multiprocessing, "get_context", lambda _method: context)

    with pytest.raises(PdfResourceLimitError) as error:
        _run_pdf_process(
            tmp_path / "unused.pdf",
            max_input_bytes=1,
            max_pages=1,
            max_output_bytes=1,
            timeout_seconds=0.01,
        )

    assert error.value.error_code == "PDF_PROCESSING_TIMEOUT"
    assert processes[0].killed


def test_pdf_process_cleanup_reports_surviving_child_and_retains_result_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeProcess:
        def __init__(self) -> None:
            self.alive = False
            self.join_timeouts: list[float | None] = []
            self.terminated = False
            self.killed = False
            self.closed = False

        def start(self) -> None:
            self.alive = True

        def join(self, timeout: float | None = None) -> None:
            self.join_timeouts.append(timeout)

        def is_alive(self) -> bool:
            return self.alive

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

        def close(self) -> None:
            assert not self.alive
            self.closed = True

    real_pipe = multiprocessing.get_context("spawn").Pipe
    original_mkdtemp = pdf_extraction.tempfile.mkdtemp
    result_paths: list[Path] = []
    processes: list[FakeProcess] = []
    cleanup_finished = threading.Event()
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)

    def create_result_directory(
        suffix: str | None = None,
        prefix: str | None = None,
        _dir: str | None = None,
    ) -> str:
        result_path = Path(original_mkdtemp(suffix=suffix, prefix=prefix, dir=tmp_path))
        result_paths.append(result_path)
        return str(result_path)

    original_rmtree = pdf_extraction.shutil.rmtree

    def remove_result_directory(path: str | Path, *args: object, **kwargs: object) -> None:
        original_rmtree(path, *args, **kwargs)
        if Path(path) in result_paths:
            cleanup_finished.set()

    class FakeContext:
        def Pipe(self, *, duplex: bool) -> tuple[object, object]:
            return real_pipe(duplex=duplex)

        def Process(self, **_kwargs: object) -> FakeProcess:
            process = FakeProcess()
            processes.append(process)
            return process

    monkeypatch.setattr(multiprocessing, "get_context", lambda _method: FakeContext())
    monkeypatch.setattr(pdf_extraction.tempfile, "mkdtemp", create_result_directory)
    monkeypatch.setattr(pdf_extraction.shutil, "rmtree", remove_result_directory)

    started_at = time.monotonic()
    try:
        with pytest.raises(PdfResourceLimitError) as error:
            _run_pdf_process(
                tmp_path / "unused.pdf",
                max_input_bytes=1,
                max_pages=1,
                max_output_bytes=1,
                timeout_seconds=0.01,
            )

        elapsed = time.monotonic() - started_at
        process = processes[0]
        assert error.value.error_code == "PDF_PROCESSING_TIMEOUT"
        assert any("remained alive" in note for note in error.value.__notes__)
        assert process.terminated
        assert process.killed
        assert process.closed is False
        assert process.alive
        assert all(timeout is not None for timeout in process.join_timeouts)
        assert all(
            timeout <= pdf_extraction._PROCESS_CLEANUP_WAIT_SECONDS
            for timeout in process.join_timeouts
            if timeout is not None
        )
        assert process.join_timeouts[-2:] == [
            pdf_extraction._PROCESS_CLEANUP_WAIT_SECONDS,
            pdf_extraction._PROCESS_CLEANUP_WAIT_SECONDS,
        ]
        assert elapsed < 2.5
        assert len(result_paths) == 1
        assert result_paths[0].exists()
    finally:
        if processes:
            processes[0].alive = False
            cleanup_finished.wait(1.0)
        for result_path in result_paths:
            shutil.rmtree(result_path, ignore_errors=True)


def test_pdf_result_directory_failure_closes_both_pipes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakePipe:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    receive_pipe = FakePipe()
    send_pipe = FakePipe()

    class FakeContext:
        def Pipe(self, *, duplex: bool) -> tuple[FakePipe, FakePipe]:
            assert not duplex
            return receive_pipe, send_pipe

        def Process(self, **_kwargs: object) -> None:
            raise AssertionError("process creation must follow result directory creation")

    def fail_to_create_directory(**_kwargs: object) -> str:
        raise OSError("temporary storage unavailable")

    monkeypatch.setattr(multiprocessing, "get_context", lambda _method: FakeContext())
    monkeypatch.setattr(pdf_extraction.tempfile, "mkdtemp", fail_to_create_directory)

    with pytest.raises(OSError, match="temporary storage unavailable"):
        _run_pdf_process(
            tmp_path / "unused.pdf",
            max_input_bytes=1,
            max_pages=1,
            max_output_bytes=1,
            timeout_seconds=1.0,
        )

    assert receive_pipe.closed
    assert send_pipe.closed


def _track_result_directories(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    original_mkdtemp = pdf_extraction.tempfile.mkdtemp
    result_paths: list[Path] = []

    def create_result_directory(
        suffix: str | None = None,
        prefix: str | None = None,
        dir: str | Path | None = None,
    ) -> str:
        result_path = Path(original_mkdtemp(suffix=suffix, prefix=prefix, dir=dir))
        result_paths.append(result_path)
        return str(result_path)

    monkeypatch.setattr(pdf_extraction.tempfile, "mkdtemp", create_result_directory)
    return result_paths


def test_real_pdf_child_timeout_is_reaped_and_result_directory_removed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "timeout.pdf"
    create_pdf(path)
    result_paths = _track_result_directories(monkeypatch)
    active_before = {process.pid for process in multiprocessing.active_children()}

    with pytest.raises(PdfResourceLimitError) as error:
        _run_pdf_process(
            path,
            max_input_bytes=1_000_000,
            max_pages=10,
            max_output_bytes=1_000_000,
            timeout_seconds=0.000001,
        )

    assert error.value.error_code == "PDF_PROCESSING_TIMEOUT"
    assert result_paths
    assert all(not result_path.exists() for result_path in result_paths)
    active_after = {process.pid for process in multiprocessing.active_children()}
    assert active_after <= active_before


@pytest.mark.asyncio
async def test_cancellation_waits_for_real_child_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "cancel.pdf"
    create_pdf(path)
    result_paths = _track_result_directories(monkeypatch)
    active_before = {process.pid for process in multiprocessing.active_children()}
    settings = get_settings().model_copy(update={"processing_pdf_timeout_seconds": 0.000001})
    extraction = asyncio.create_task(extract_pdf(path, settings))
    await asyncio.sleep(0)
    extraction.cancel()

    with pytest.raises(asyncio.CancelledError):
        await extraction

    assert result_paths
    assert all(not result_path.exists() for result_path in result_paths)
    active_after = {process.pid for process in multiprocessing.active_children()}
    assert active_after <= active_before


@pytest.mark.asyncio
async def test_cancelled_caller_does_not_release_live_worker_resources_and_observes_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    cancellation_wait = 0.1
    monkeypatch.setattr(
        pdf_extraction,
        "_PARSER_CANCELLATION_WAIT_SECONDS",
        cancellation_wait,
    )
    worker_started = threading.Event()
    release_worker = threading.Event()
    resource_directory = tmp_path / "parser-resource"

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        resource_directory.mkdir()
        (resource_directory / "in-use.txt").write_text("worker owns this resource")
        worker_started.set()
        try:
            release_worker.wait()
        finally:
            shutil.rmtree(resource_directory)
        raise RuntimeError("private parser failure")

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    extraction = asyncio.create_task(extract_pdf(Path("unused.pdf"), get_settings()))

    try:
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        started_at = asyncio.get_running_loop().time()
        extraction.cancel()
        await asyncio.sleep(0)
        extraction.cancel()
        with pytest.raises(asyncio.CancelledError):
            await extraction
        elapsed = asyncio.get_running_loop().time() - started_at

        assert elapsed <= cancellation_wait + 0.1
        assert pdf_extraction._PARSER_EXECUTIONS.active_count() == 1
        assert (resource_directory / "in-use.txt").exists()
        assert any(
            getattr(record, "error_code", None) == "PDF_PARSER_CANCELLATION_TIMEOUT"
            for record in caplog.records
        )

        release_worker.set()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
        assert pdf_extraction._PARSER_EXECUTIONS.active_count() == 0
        assert not resource_directory.exists()
        assert any(
            getattr(record, "error_code", None) == "PDF_PARSER_EXECUTION_FAILED"
            for record in caplog.records
        )
        assert "private parser failure" not in caplog.text
    finally:
        release_worker.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_concurrent_parser_executions_are_tracked_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = (threading.Event(), threading.Event())
    release = (threading.Event(), threading.Event())

    def blocked_parser(path: Path, **_kwargs: object) -> PdfExtractionResult:
        index = int(path.stem)
        started[index].set()
        release[index].wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    extractions = tuple(
        asyncio.create_task(extract_pdf(Path(f"{index}.pdf"), get_settings())) for index in range(2)
    )

    try:
        assert await asyncio.to_thread(started[0].wait, 1.0)
        assert await asyncio.to_thread(started[1].wait, 1.0)
        assert pdf_extraction._PARSER_EXECUTIONS.active_count() == 2
        release[0].set()
        release[1].set()
        results = await asyncio.gather(*extractions)
        assert results == [create_extraction_result(), create_extraction_result()]
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
    finally:
        release[0].set()
        release[1].set()
        await asyncio.gather(*extractions, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_bounded_admission_rejects_overflow_and_keeps_queued_cancelled_work_owned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=2)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    monkeypatch.setattr(pdf_extraction, "_PARSER_CANCELLATION_WAIT_SECONDS", 0.0)
    first_started = threading.Event()
    release_first = threading.Event()
    parser_calls: list[str] = []

    def blocked_first(path: Path, **_kwargs: object) -> PdfExtractionResult:
        parser_calls.append(path.stem)
        if path.stem == "first":
            first_started.set()
            release_first.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_first)
    first = asyncio.create_task(extract_pdf(Path("first.pdf"), get_settings()))
    queued: asyncio.Task[PdfExtractionResult] | None = None
    queued_directory_path: Path | None = None

    try:
        assert await asyncio.to_thread(first_started.wait, 1.0)
        with PdfInputDirectory() as queued_directory:
            queued_directory_path = queued_directory.path
            queued_path = queued_directory.path / "queued.pdf"
            queued_path.write_bytes(b"queued PDF")
            queued = asyncio.create_task(
                extract_pdf(
                    queued_path,
                    get_settings(),
                    input_directory=queued_directory,
                )
            )
            await asyncio.sleep(0)
            assert registry.active_count() == 2
            queued.cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued
            assert queued_path.is_file()
            assert queued_directory.path.is_dir()

            with PdfInputDirectory() as rejected_directory:
                rejected_path = rejected_directory.path / "rejected.pdf"
                rejected_path.write_bytes(b"rejected PDF")
                with pytest.raises(PdfParserOverloadedError):
                    await extract_pdf(
                        rejected_path,
                        get_settings(),
                        input_directory=rejected_directory,
                    )
                assert rejected_path.is_file()
            assert not rejected_path.exists()

        assert queued_directory_path.is_dir()
        release_first.set()
        assert await first == create_extraction_result()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
        assert not queued_directory_path.exists()
        assert parser_calls == ["first", "queued"]
        assert registry.active_count() == 0
    finally:
        release_first.set()
        if queued is not None:
            await asyncio.gather(queued, return_exceptions=True)
        await asyncio.gather(first, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_concurrent_thread_submissions_cannot_exceed_admission_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=2)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    worker_started = threading.Event()
    release_worker = threading.Event()
    submit_barrier = threading.Barrier(8)
    accepted: list[object] = []
    rejected: list[PdfParserOverloadedError] = []
    result_lock = threading.Lock()

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)

    def submit_from_thread(index: int) -> None:
        submit_barrier.wait()
        try:
            future = registry.submit(
                Path(f"race-{index}.pdf"),
                max_input_bytes=1_000,
                max_pages=10,
                max_output_bytes=1_000,
                timeout_seconds=1.0,
            )
        except PdfParserOverloadedError as error:
            with result_lock:
                rejected.append(error)
        else:
            with result_lock:
                accepted.append(future)

    submitters = [threading.Thread(target=submit_from_thread, args=(index,)) for index in range(8)]
    try:
        for submitter in submitters:
            submitter.start()
        for submitter in submitters:
            await asyncio.to_thread(submitter.join, 1.0)

        assert all(not submitter.is_alive() for submitter in submitters)
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        assert len(accepted) == 2
        assert len(rejected) == 6
        assert registry.active_count() == 2

        release_worker.set()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
        assert registry.active_count() == 0
    finally:
        release_worker.set()
        for submitter in submitters:
            if submitter.is_alive():
                await asyncio.to_thread(submitter.join, 1.0)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_shutdown_closes_admission_and_concurrent_shutdowns_share_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    worker_started = threading.Event()
    release_worker = threading.Event()

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    extraction = asyncio.create_task(extract_pdf(Path("shutdown.pdf"), get_settings()))
    try:
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        assert await asyncio.gather(
            pdf_extraction.shutdown_pdf_parser_executions(0.0),
            pdf_extraction.shutdown_pdf_parser_executions(0.0),
        ) == [1, 1]
        assert not registry._accepting

        with pytest.raises(PdfParserAdmissionClosedError):
            await extract_pdf(Path("after-shutdown.pdf"), get_settings())

        release_worker.set()
        assert await extraction == create_extraction_result()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
    finally:
        release_worker.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_submit_racing_shutdown_is_drained_and_later_work_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    worker_started = threading.Event()
    release_worker = threading.Event()
    submit_entered_executor = threading.Event()
    release_submit = threading.Event()
    close_attempted = threading.Event()
    future_values: list[Future[PdfExtractionResult]] = []
    shutdown_results: list[int] = []

    def blocked_parser(*_args: Any, **_kwargs: Any) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    real_executor_submit = registry._executor.submit

    def gated_executor_submit(
        *args: Any,
        **kwargs: Any,
    ) -> Future[PdfExtractionResult]:
        submit_entered_executor.set()
        if not release_submit.wait(3.0):
            raise TimeoutError("test submission release was not signalled")
        return real_executor_submit(*args, **kwargs)

    monkeypatch.setattr(registry._executor, "submit", gated_executor_submit)
    real_close_admission = registry.close_admission

    def signal_close_attempt() -> None:
        close_attempted.set()
        real_close_admission()

    monkeypatch.setattr(registry, "close_admission", signal_close_attempt)

    with PdfInputDirectory() as input_directory:
        input_path = input_directory.path / "accepted.pdf"
        input_path.write_bytes(b"accepted parser input")

        def submit() -> None:
            future_values.append(
                registry.submit(
                    input_path,
                    max_input_bytes=1_000,
                    max_pages=10,
                    max_output_bytes=1_000,
                    timeout_seconds=1.0,
                    input_directory=input_directory,
                )
            )

        def shutdown() -> None:
            shutdown_results.append(asyncio.run(pdf_extraction.shutdown_pdf_parser_executions(0.0)))

        submitter = threading.Thread(target=submit)
        shutdown_thread = threading.Thread(target=shutdown)
        submitter.start()
        shutdown_thread_started = False
        try:
            assert await asyncio.to_thread(submit_entered_executor.wait, 1.0)
            shutdown_thread.start()
            shutdown_thread_started = True
            assert await asyncio.to_thread(close_attempted.wait, 1.0)
            release_submit.set()
            await asyncio.to_thread(submitter.join, 1.0)
            await asyncio.to_thread(shutdown_thread.join, 1.0)

            assert not submitter.is_alive()
            assert not shutdown_thread.is_alive()
            assert len(future_values) == 1
            assert shutdown_results == [1]
            assert not registry._accepting
            assert await asyncio.to_thread(worker_started.wait, 1.0)
            assert registry.active_count() == 1
            assert input_path.is_file()
            with PdfInputDirectory() as rejected_directory:
                with pytest.raises(PdfParserAdmissionClosedError):
                    registry.submit(
                        rejected_directory.path / "rejected.pdf",
                        max_input_bytes=1_000,
                        max_pages=10,
                        max_output_bytes=1_000,
                        timeout_seconds=1.0,
                        input_directory=rejected_directory,
                    )
                assert rejected_directory.path.is_dir()

            release_worker.set()
            result = await asyncio.wrap_future(future_values[0])
            assert result == create_extraction_result()
            assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
            assert not input_directory.path.exists()
            assert registry.active_count() == 0
        finally:
            release_submit.set()
            release_worker.set()
            if submitter.is_alive():
                await asyncio.to_thread(submitter.join, 1.0)
            if shutdown_thread_started and shutdown_thread.is_alive():
                await asyncio.to_thread(shutdown_thread.join, 1.0)
            if future_values:
                await asyncio.gather(asyncio.wrap_future(future_values[0]), return_exceptions=True)
            await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_reaper_retries_transient_thread_start_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    process_is_alive = True
    process_checked = threading.Event()
    process_closed = threading.Event()
    start_attempts: list[str] = []

    class TrackedProcess:
        def is_alive(self) -> bool:
            process_checked.set()
            return process_is_alive

        def join(self, timeout: float | None = None) -> None:
            assert timeout == 0

        def close(self) -> None:
            process_closed.set()

    real_thread_start = threading.Thread.start

    def fail_first_reaper_start(thread: threading.Thread) -> None:
        if thread.name == "pdf-child-reaper":
            start_attempts.append(thread.name)
            if len(start_attempts) == 1:
                raise RuntimeError("injected transient thread-start failure")
        real_thread_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_first_reaper_start)
    result_directory = tmp_path / "reaper-result"
    result_directory.mkdir()
    process = TrackedProcess()
    registry.adopt_unowned_child(process, result_directory)

    try:
        assert await asyncio.to_thread(process_checked.wait, 1.0)
        assert registry.active_count() == 1
        assert registry.surviving_child_count() == 1
        assert result_directory.is_dir()
        assert any(
            getattr(record, "error_code", None) == "PDF_PARSER_REAPER_START_FAILED"
            for record in caplog.records
        )

        process_is_alive = False
        assert await pdf_extraction.drain_pdf_parser_executions(2.0) == 0
        assert process_closed.is_set()
        assert not result_directory.exists()
        assert registry.active_count() == 0
        assert registry.surviving_child_count() == 0
        assert len(start_attempts) == 2
    finally:
        process_is_alive = False
        await pdf_extraction.drain_pdf_parser_executions(2.0)


@pytest.mark.asyncio
async def test_real_surviving_child_transfers_handle_and_directory_to_reaper(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    context = multiprocessing.get_context("spawn")
    child_started = context.Event()
    release_child = context.Event()
    result_directories = _track_result_directories(monkeypatch)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTION_MAX_WORKERS", 1)
    monkeypatch.setattr(pdf_extraction, "_PROCESS_CLEANUP_WAIT_SECONDS", 0.05)
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)

    class NonTerminatingProcess:
        def __init__(self, process: Any) -> None:
            self._process = process
            self.closed = False

        @property
        def pid(self) -> int | None:
            return self._process.pid

        def start(self) -> None:
            self._process.start()

        def join(self, timeout: float | None = None) -> None:
            self._process.join(timeout=timeout)

        def is_alive(self) -> bool:
            return self._process.is_alive()

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

        def close(self) -> None:
            self._process.close()
            self.closed = True

    processes: list[NonTerminatingProcess] = []

    class NonTerminatingContext:
        def Pipe(self, *, duplex: bool) -> tuple[Any, Any]:
            return context.Pipe(duplex=duplex)

        def Process(self, *, target: Any, args: tuple[Any, ...]) -> NonTerminatingProcess:
            process = context.Process(
                target=target,
                args=(*args, child_started, release_child),
            )
            wrapper = NonTerminatingProcess(process)
            processes.append(wrapper)
            return wrapper

    monkeypatch.setattr(
        pdf_extraction,
        "_pdf_process_entry",
        _blocked_pdf_child_entry,
    )
    monkeypatch.setattr(
        pdf_extraction.multiprocessing,
        "get_context",
        lambda _method: NonTerminatingContext(),
    )

    source = tmp_path / "surviving-child.pdf"
    create_pdf(source)
    settings = get_settings().model_copy(update={"processing_pdf_timeout_seconds": 0.01})
    extraction = asyncio.create_task(extract_pdf(source, settings))

    try:
        assert await asyncio.to_thread(child_started.wait, 3.0)
        with pytest.raises(PdfResourceLimitError) as error:
            await asyncio.wait_for(extraction, timeout=3.0)
        assert error.value.error_code == "PDF_PROCESSING_TIMEOUT"

        assert len(processes) == 1
        child = processes[0]
        assert child.is_alive()
        assert not child.closed
        assert result_directories and result_directories[0].is_dir()
        assert registry.active_count() == 1
        assert registry.surviving_child_count() == 1

        assert await pdf_extraction.shutdown_pdf_parser_executions(0.0) == 1
        shutdown_record = next(
            record
            for record in caplog.records
            if getattr(record, "error_code", None) == "PDF_PARSER_SHUTDOWN_DRAIN_TIMEOUT"
        )
        assert shutdown_record.__dict__["unresolved_child_survivor_count"] == 1

        release_child.set()
        assert await pdf_extraction.drain_pdf_parser_executions(3.0) == 0
        assert child.closed
        assert result_directories and not result_directories[0].exists()
        assert registry.active_count() == 0
        assert registry.surviving_child_count() == 0
    finally:
        release_child.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(3.0)


@pytest.mark.asyncio
async def test_shutdown_drain_waits_until_parser_worker_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_started = threading.Event()
    release_worker = threading.Event()

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    extraction = asyncio.create_task(extract_pdf(Path("unused.pdf"), get_settings()))
    try:
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        drain = asyncio.create_task(pdf_extraction.drain_pdf_parser_executions(1.0))
        await asyncio.sleep(0)
        assert not drain.done()
        release_worker.set()
        assert await drain == 0
        assert await extraction == create_extraction_result()
    finally:
        release_worker.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


@pytest.mark.asyncio
async def test_shutdown_drain_timeout_leaves_parser_execution_owned(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker_started = threading.Event()
    release_worker = threading.Event()

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)
    extraction = asyncio.create_task(extract_pdf(Path("unused.pdf"), get_settings()))
    try:
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        assert await pdf_extraction.drain_pdf_parser_executions(0.0) == 1
        assert pdf_extraction._PARSER_EXECUTIONS.active_count() == 1
        assert any(
            getattr(record, "error_code", None) == "PDF_PARSER_SHUTDOWN_DRAIN_TIMEOUT"
            for record in caplog.records
        )
        release_worker.set()
        assert await pdf_extraction.drain_pdf_parser_executions(1.0) == 0
        assert await extraction == create_extraction_result()
    finally:
        release_worker.set()
        await asyncio.gather(extraction, return_exceptions=True)
        await pdf_extraction.drain_pdf_parser_executions(1.0)


def test_parser_execution_completes_after_asyncio_run_closes_its_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_started = threading.Event()
    release_worker = threading.Event()
    monkeypatch.setattr(pdf_extraction, "_PARSER_CANCELLATION_WAIT_SECONDS", 0.0)

    def blocked_parser(*_args: object, **_kwargs: object) -> PdfExtractionResult:
        worker_started.set()
        release_worker.wait()
        return create_extraction_result()

    monkeypatch.setattr(pdf_extraction, "_run_pdf_process", blocked_parser)

    async def cancel_and_close_loop() -> None:
        extraction = asyncio.create_task(extract_pdf(Path("unused.pdf"), get_settings()))
        assert await asyncio.to_thread(worker_started.wait, 1.0)
        extraction.cancel()
        with pytest.raises(asyncio.CancelledError):
            await extraction
        assert await pdf_extraction.drain_pdf_parser_executions(0.0) == 1

    try:
        asyncio.run(cancel_and_close_loop())
        assert pdf_extraction._PARSER_EXECUTIONS.active_count() == 1
        release_worker.set()
        assert asyncio.run(pdf_extraction.drain_pdf_parser_executions(1.0)) == 0
    finally:
        release_worker.set()
        asyncio.run(pdf_extraction.drain_pdf_parser_executions(1.0))


@pytest.mark.parametrize("failure", ["startup", "ipc"])
def test_process_start_and_ipc_failures_are_infrastructure_errors(
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    real_pipe = multiprocessing.get_context("spawn").Pipe

    class FakeProcess:
        pid: int | None = None

        def start(self) -> None:
            if failure == "startup":
                raise OSError("private operating system detail")
            self.pid = 1

        def join(self, timeout: float | None = None) -> None:
            self.pid = None

        def is_alive(self) -> bool:
            return self.pid is not None

        def terminate(self) -> None:
            self.pid = None

        def kill(self) -> None:
            self.pid = None

        def close(self) -> None:
            return None

    class FakeContext:
        def Pipe(self, *, duplex: bool) -> tuple[object, object]:
            return real_pipe(duplex=duplex)

        def Process(self, **_kwargs: object) -> FakeProcess:
            return FakeProcess()

    monkeypatch.setattr(multiprocessing, "get_context", lambda _method: FakeContext())

    with pytest.raises(PdfProcessingInfrastructureError) as error:
        _run_pdf_process(
            tmp_path / "unused.pdf",
            max_input_bytes=1,
            max_pages=1,
            max_output_bytes=1,
            timeout_seconds=1.0,
        )

    assert "private operating system detail" not in str(error.value)


def test_cleanup_failure_does_not_replace_primary_process_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    real_pipe = multiprocessing.get_context("spawn").Pipe
    primary_error = RuntimeError("primary join failure")
    registry = pdf_extraction._PdfParserExecutions(max_workers=1, max_admitted=1)
    monkeypatch.setattr(pdf_extraction, "_PARSER_EXECUTIONS", registry)
    processes: list[Any] = []
    directory_removed = threading.Event()

    class FakeProcess:
        pid: int | None = None

        def start(self) -> None:
            self.pid = 1

        def join(self, timeout: float | None = None) -> None:
            if self.pid is not None:
                raise primary_error

        def is_alive(self) -> bool:
            return self.pid is not None

        def terminate(self) -> None:
            raise RuntimeError("cleanup termination failure")

        def kill(self) -> None:
            raise AssertionError("kill should follow a successful bounded terminate wait")

        def close(self) -> None:
            if self.pid is not None:
                raise RuntimeError("cleanup process-handle failure")

    original_rmtree = pdf_extraction.shutil.rmtree

    def remove_result_directory(path: str | Path, *args: Any, **kwargs: Any) -> None:
        original_rmtree(path, *args, **kwargs)
        directory_removed.set()

    class FakeContext:
        def Pipe(self, *, duplex: bool) -> tuple[object, object]:
            return real_pipe(duplex=duplex)

        def Process(self, **_kwargs: object) -> FakeProcess:
            process = FakeProcess()
            processes.append(process)
            return process

    monkeypatch.setattr(multiprocessing, "get_context", lambda _method: FakeContext())
    monkeypatch.setattr(pdf_extraction.shutil, "rmtree", remove_result_directory)

    with pytest.raises(RuntimeError) as error:
        _run_pdf_process(
            tmp_path / "unused.pdf",
            max_input_bytes=1,
            max_pages=1,
            max_output_bytes=1,
            timeout_seconds=1.0,
        )

    assert error.value is primary_error
    assert registry.active_count() == 1
    processes[0].pid = None
    assert directory_removed.wait(1.0)
    deadline = time.monotonic() + 1.0
    while registry.active_count() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert registry.active_count() == 0
