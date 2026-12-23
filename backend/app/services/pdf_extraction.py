import asyncio
import errno
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import get_logger
from backend.app.services.file_format_detection import (
    DetectedFileFormat,
    FileDetectionError,
    detect_file_format,
)
from backend.app.services.parser_sandbox import (
    ParserSandboxError,
    apply_pdf_parser_sandbox,
    prevent_parent_process_inspection,
)

_PROCESS_CLEANUP_WAIT_SECONDS = 1.0
_PARSER_CANCELLATION_WAIT_SECONDS = _PROCESS_CLEANUP_WAIT_SECONDS * 2 + 0.5
_PARSER_EXECUTION_MAX_WORKERS = 2
_PARSER_EXECUTION_MAX_ADMITTED = 8
_PARSER_EXECUTION_POLL_SECONDS = 0.01
_PARSER_CHILD_REAPER_POLL_SECONDS = 0.1
_PARSER_SHUTDOWN_DRAIN_SECONDS = 5.0
_PARSER_ENVIRONMENT_ALLOWLIST = frozenset(
    {
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "LC_MESSAGES",
        "LC_TIME",
        "PATH",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "WINDIR",
    }
)
logger = get_logger(__name__)


class PdfExtractionError(Exception):
    """Base exception for PDF extraction failures."""


class UnsupportedDocumentFormatError(PdfExtractionError):
    """Raised when the supplied file is not a supported PDF."""


class InvalidPdfError(PdfExtractionError):
    """Raised when the supplied file is not a readable PDF."""


class EncryptedPdfError(PdfExtractionError):
    """Raised when a PDF requires a password."""


class PdfResourceLimitError(PdfExtractionError):
    """Raised when a deterministic PDF resource limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class PdfProcessingInfrastructureError(PdfExtractionError):
    """Raised when the isolated parser cannot start, communicate, or finish safely."""


class PdfParserOverloadedError(PdfProcessingInfrastructureError):
    """Raised when the bounded parser admission capacity is exhausted."""


class PdfParserAdmissionClosedError(PdfProcessingInfrastructureError):
    """Raised when parser admission has closed for process shutdown."""


@dataclass(frozen=True, slots=True)
class PdfPageText:
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class PdfMetadata:
    title: str | None
    author: str | None
    subject: str | None
    creator: str | None
    producer: str | None


@dataclass(frozen=True, slots=True)
class PdfExtractionResult:
    metadata: PdfMetadata
    page_count: int
    pages: tuple[PdfPageText, ...]


class PdfInputDirectory:
    """Temporary input directory whose cleanup transfers with parser admission."""

    def __init__(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(prefix="forgestruct-pdf-input-")
        self.path = Path(self._temporary_directory.name)
        self._lock = threading.Lock()
        self._owner = "caller"

    def __enter__(self) -> "PdfInputDirectory":
        return self

    def __exit__(self, _exc_type: object, _exc_value: object, _traceback: object) -> None:
        try:
            self._cleanup_if_caller_owned()
        except Exception:
            try:
                self._cleanup_if_caller_owned()
            except Exception:
                if _exc_type is None:
                    raise
                logger.warning(
                    "PDF parser input resource cleanup failed",
                    extra={
                        "event": "safe_failure",
                        "error_code": "PDF_PARSER_RESOURCE_CLEANUP_FAILED",
                    },
                )

    def _transfer_to_execution(self) -> None:
        with self._lock:
            if self._owner != "caller":
                raise RuntimeError("The PDF input directory is not caller-owned.")
            self._owner = "execution"

    def _return_to_caller(self) -> None:
        with self._lock:
            if self._owner == "execution":
                self._owner = "caller"

    def _cleanup_if_caller_owned(self) -> None:
        with self._lock:
            if self._owner == "caller":
                self._cleanup_temporary_directory()
                self._owner = "resolved"

    def _cleanup_if_execution_owned(self) -> None:
        with self._lock:
            if self._owner == "execution":
                self._cleanup_temporary_directory()
                self._owner = "resolved"

    def _cleanup_temporary_directory(self) -> None:
        try:
            self._temporary_directory.cleanup()
        except Exception:
            if self.path.exists():
                shutil.rmtree(self.path)
        if self.path.exists():
            shutil.rmtree(self.path)


@dataclass(slots=True, eq=False)
class _SurvivingPdfChild:
    process: Any | None
    result_directory: Path | None
    joined: bool = False
    handle_closed: bool = False
    result_directory_removed: bool = False
    failure_logged: bool = False
    survivor: bool = True


@dataclass(slots=True, eq=False)
class _ParserExecution:
    input_directory: PdfInputDirectory | None = None
    future: Future[PdfExtractionResult] | None = None
    execution_done: bool = False
    child: _SurvivingPdfChild | None = None
    finalizing: bool = False
    cleanup_failure_logged: bool = False


class _PdfChildProcess:
    def __init__(self, command: list[str]) -> None:
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_build_pdf_child_environment(),
            close_fds=True,
        )

    @property
    def pid(self) -> int | None:
        return self._process.pid

    @property
    def exitcode(self) -> int | None:
        return self._process.poll()

    def is_alive(self) -> bool:
        return self._process.poll() is None

    def join(self, timeout: float | None = None) -> None:
        with suppress(subprocess.TimeoutExpired):
            self._process.wait(timeout=timeout)

    def terminate(self) -> None:
        self._process.terminate()

    def kill(self) -> None:
        self._process.kill()

    def read_status(self) -> str:
        if self._process.stdout is None:
            return f"failed:child-exit-{self.exitcode}"
        output = self._process.stdout.read(256)
        lines = output.decode("ascii", errors="replace").splitlines()
        return lines[0] if lines else f"failed:child-exit-{self.exitcode}"

    def close(self) -> None:
        if self._process.stdout is not None and not self._process.stdout.closed:
            self._process.stdout.close()


def _log_parser_execution_failure() -> None:
    logger.warning(
        "PDF parser execution failed",
        extra={
            "event": "safe_failure",
            "error_code": "PDF_PARSER_EXECUTION_FAILED",
        },
    )


class _PdfParserExecutions:
    """Own bounded parser executions and child survivors process-wide."""

    def __init__(
        self,
        *,
        max_workers: int = _PARSER_EXECUTION_MAX_WORKERS,
        max_admitted: int = _PARSER_EXECUTION_MAX_ADMITTED,
    ) -> None:
        if max_workers < 1 or max_admitted < max_workers:
            raise ValueError("Parser admission must cover at least one worker.")
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="pdf-parser",
        )
        self._max_admitted = max_admitted
        self._condition = threading.Condition()
        self._active: set[_ParserExecution] = set()
        self._accepting = True
        self._reaper_thread: threading.Thread | None = None

    def submit(
        self,
        path: Path,
        *,
        max_input_bytes: int,
        max_pages: int,
        max_output_bytes: int,
        max_memory_bytes: int = 536870912,
        cpu_limit_seconds: int = 60,
        sandbox_required: bool = False,
        timeout_seconds: float,
        input_directory: PdfInputDirectory | None = None,
    ) -> Future[PdfExtractionResult]:
        started = threading.Event()
        record = _ParserExecution(input_directory=input_directory)

        def execute() -> PdfExtractionResult:
            started.wait()
            return _run_pdf_process(
                path,
                max_input_bytes=max_input_bytes,
                max_pages=max_pages,
                max_output_bytes=max_output_bytes,
                max_memory_bytes=max_memory_bytes,
                cpu_limit_seconds=cpu_limit_seconds,
                sandbox_required=sandbox_required,
                timeout_seconds=timeout_seconds,
                execution=record,
            )

        with self._condition:
            if not self._accepting:
                raise PdfParserAdmissionClosedError(
                    "PDF parser admission is closed for application shutdown."
                )
            if len(self._active) >= self._max_admitted:
                raise PdfParserOverloadedError("PDF parser capacity is temporarily exhausted.")

            if input_directory is not None:
                input_directory._transfer_to_execution()
            try:
                future = self._executor.submit(execute)
            except BaseException:
                if input_directory is not None:
                    input_directory._return_to_caller()
                raise
            record.future = future
            self._active.add(record)

            def completed(completed_future: Future[PdfExtractionResult]) -> None:
                self._execution_completed(record, completed_future)

            future.add_done_callback(completed)
            # The worker cannot use transferred resources until the record is registered.
            started.set()
            return future

    def active_count(self) -> int:
        with self._condition:
            return len(self._active)

    def surviving_child_count(self) -> int:
        with self._condition:
            return sum(
                record.child is not None and record.child.survivor for record in self._active
            )

    def close_admission(self) -> None:
        with self._condition:
            self._accepting = False
            self._condition.notify_all()

    def _execution_completed(
        self,
        record: _ParserExecution,
        execution: Future[PdfExtractionResult],
    ) -> None:
        try:
            error = execution.exception()
            if error is not None:
                _log_parser_execution_failure()
        except BaseException:
            # Reading an unusual Future failure must not strand its registry entry.
            with suppress(BaseException):
                _log_parser_execution_failure()
        finally:
            with self._condition:
                record.execution_done = True
                self._condition.notify_all()
            self._try_finalize(record)

    def transfer_surviving_child(
        self,
        record: _ParserExecution,
        process: Any,
        result_directory: Path | None,
    ) -> None:
        with self._condition:
            record.child = _SurvivingPdfChild(process, result_directory)
            self._ensure_reaper_locked()
            self._condition.notify_all()
        self._log_safely(
            "PDF parser child remains alive and is owned by the cleanup reaper",
            "PDF_PARSER_CHILD_SURVIVOR_TRACKED",
        )

    def transfer_cleanup_resources(
        self,
        record: _ParserExecution,
        process: Any | None,
        result_directory: Path | None,
        *,
        process_handle_closed: bool,
    ) -> None:
        with self._condition:
            record.child = _SurvivingPdfChild(
                None if process_handle_closed else process,
                result_directory,
                joined=True,
                handle_closed=process_handle_closed,
                survivor=False,
            )
            self._ensure_reaper_locked()
            self._condition.notify_all()
        self._log_safely(
            "PDF parser cleanup resources remain owned by the cleanup reaper",
            "PDF_PARSER_CLEANUP_OWNERSHIP_TRANSFERRED",
        )

    def adopt_unowned_child(self, process: Any, result_directory: Path | None) -> None:
        record = _ParserExecution(execution_done=True)
        with self._condition:
            self._active.add(record)
            record.child = _SurvivingPdfChild(process, result_directory)
            self._ensure_reaper_locked()
            self._condition.notify_all()
        self._log_safely(
            "PDF parser child remains alive and is owned by the cleanup reaper",
            "PDF_PARSER_CHILD_SURVIVOR_TRACKED",
        )

    def adopt_unowned_cleanup_resources(
        self,
        process: Any | None,
        result_directory: Path | None,
        *,
        process_handle_closed: bool,
    ) -> None:
        record = _ParserExecution(execution_done=True)
        with self._condition:
            self._active.add(record)
            record.child = _SurvivingPdfChild(
                None if process_handle_closed else process,
                result_directory,
                joined=True,
                handle_closed=process_handle_closed,
                survivor=False,
            )
            self._ensure_reaper_locked()
            self._condition.notify_all()
        self._log_safely(
            "PDF parser cleanup resources remain owned by the cleanup reaper",
            "PDF_PARSER_CLEANUP_OWNERSHIP_TRANSFERRED",
        )

    def _try_finalize(self, record: _ParserExecution) -> None:
        with self._condition:
            if (
                record not in self._active
                or not record.execution_done
                or record.child is not None
                or record.finalizing
            ):
                return
            record.finalizing = True

        cleanup_succeeded = True
        try:
            if record.input_directory is not None:
                record.input_directory._cleanup_if_execution_owned()
        except BaseException:
            cleanup_succeeded = False
            if not record.cleanup_failure_logged:
                record.cleanup_failure_logged = True
                self._log_safely(
                    "PDF parser input resource cleanup failed",
                    "PDF_PARSER_RESOURCE_CLEANUP_FAILED",
                )

        with self._condition:
            record.finalizing = False
            if cleanup_succeeded:
                record.input_directory = None
                self._active.discard(record)
            else:
                self._ensure_reaper_locked()
            self._condition.notify_all()

    def _ensure_reaper_locked(self) -> None:
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            return
        for _attempt in range(2):
            reaper = threading.Thread(
                target=self._reaper_loop,
                name="pdf-child-reaper",
                daemon=True,
            )
            self._reaper_thread = reaper
            try:
                reaper.start()
                return
            except BaseException:
                if reaper.is_alive():
                    return
                self._reaper_thread = None
                self._log_safely(
                    "PDF parser cleanup reaper could not start",
                    "PDF_PARSER_REAPER_START_FAILED",
                )
        self._log_safely(
            "PDF parser cleanup reaper startup retries were exhausted; resources remain tracked",
            "PDF_PARSER_REAPER_START_EXHAUSTED",
        )

    def retry_reaper_start_for_pending_cleanup(self) -> None:
        with self._condition:
            if any(
                record.child is not None
                or (record.execution_done and record.input_directory is not None)
                for record in self._active
            ):
                self._ensure_reaper_locked()

    def _reaper_loop(self) -> None:
        while True:
            with self._condition:
                records = tuple(self._active)
                has_reaper_work = any(
                    record.child is not None
                    or (record.execution_done and record.input_directory is not None)
                    for record in records
                )
                if not has_reaper_work:
                    self._reaper_thread = None
                    return

            for record in records:
                with self._condition:
                    child = record.child
                    execution_done = record.execution_done
                if child is not None:
                    self._reap_child(record, child)
                elif execution_done:
                    self._try_finalize(record)

            with self._condition:
                self._condition.wait(timeout=_PARSER_CHILD_REAPER_POLL_SECONDS)

    def _reap_child(
        self,
        record: _ParserExecution,
        child: _SurvivingPdfChild,
    ) -> None:
        try:
            if child.result_directory is None:
                child.result_directory_removed = True
            if child.process is not None and not child.joined:
                if child.process.is_alive():
                    return
                child.process.join(timeout=0)
                child.joined = True
            elif child.process is None:
                child.joined = True
            if child.process is not None and not child.handle_closed:
                child.process.close()
                child.handle_closed = True
            if not child.result_directory_removed and child.result_directory is not None:
                with suppress(FileNotFoundError):
                    shutil.rmtree(child.result_directory)
                child.result_directory_removed = True
        except BaseException:
            if not child.failure_logged:
                child.failure_logged = True
                self._log_safely(
                    "PDF parser child cleanup remains unresolved",
                    "PDF_PARSER_CHILD_REAPER_FAILED",
                )
            return

        if not child.joined or not child.handle_closed or not child.result_directory_removed:
            return
        with self._condition:
            if record.child is child:
                record.child = None
                self._condition.notify_all()
        self._try_finalize(record)

    @staticmethod
    def _log_safely(message: str, error_code: str) -> None:
        with suppress(BaseException):
            logger.warning(
                message,
                extra={"event": "safe_failure", "error_code": error_code},
            )


_PARSER_EXECUTIONS = _PdfParserExecutions()


async def drain_pdf_parser_executions(
    timeout_seconds: float = _PARSER_SHUTDOWN_DRAIN_SECONDS,
) -> int:
    """Wait a bounded time for process-wide parser work; return the unresolved count."""

    _PARSER_EXECUTIONS.retry_reaper_start_for_pending_cleanup()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, timeout_seconds)
    while (active_count := _PARSER_EXECUTIONS.active_count()) > 0:
        remaining = deadline - loop.time()
        if remaining <= 0:
            surviving_children = _PARSER_EXECUTIONS.surviving_child_count()
            logger.warning(
                "PDF parser executions or child survivors remain after the shutdown drain",
                extra={
                    "event": "safe_failure",
                    "error_code": "PDF_PARSER_SHUTDOWN_DRAIN_TIMEOUT",
                    "active_execution_count": active_count,
                    "unresolved_child_survivor_count": surviving_children,
                },
            )
            return active_count
        await asyncio.sleep(min(_PARSER_EXECUTION_POLL_SECONDS, remaining))
    return 0


async def shutdown_pdf_parser_executions(
    timeout_seconds: float = _PARSER_SHUTDOWN_DRAIN_SECONDS,
) -> int:
    """Close parser admission, then drain executions and child cleanup ownership."""

    _PARSER_EXECUTIONS.close_admission()
    return await drain_pdf_parser_executions(timeout_seconds)


def _extract_pdf_sync(
    path: Path,
    *,
    max_input_bytes: int,
    max_pages: int,
    max_output_bytes: int,
) -> PdfExtractionResult:
    """Extract metadata and text from a PDF without modifying the source."""

    try:
        file_stat = path.lstat()
    except OSError as exc:
        raise InvalidPdfError("The PDF source cannot be inspected.") from exc

    if not stat.S_ISREG(file_stat.st_mode):
        raise InvalidPdfError("The PDF source must be a regular file.")
    if file_stat.st_size > max_input_bytes:
        raise PdfResourceLimitError(
            "PDF_INPUT_LIMIT_EXCEEDED",
            "PDF input exceeds the configured size limit.",
        )

    try:
        detection = detect_file_format(path, max_input_bytes=max_input_bytes)
    except FileDetectionError as exc:
        raise InvalidPdfError("The PDF source cannot be read.") from exc

    if detection.file_format != DetectedFileFormat.PDF:
        raise UnsupportedDocumentFormatError("The supplied file does not contain a PDF signature.")

    try:
        with path.open("rb") as source:
            reader = PdfReader(source, strict=False)

            if reader.is_encrypted:
                raise EncryptedPdfError("The PDF is encrypted and requires a password.")

            page_count = len(reader.pages)
            if page_count > max_pages:
                raise PdfResourceLimitError(
                    "PDF_PAGE_LIMIT_EXCEEDED",
                    "PDF page count exceeds the configured limit.",
                )

            raw_metadata = reader.metadata

            metadata = PdfMetadata(
                title=raw_metadata.title if raw_metadata else None,
                author=raw_metadata.author if raw_metadata else None,
                subject=raw_metadata.subject if raw_metadata else None,
                creator=raw_metadata.creator if raw_metadata else None,
                producer=raw_metadata.producer if raw_metadata else None,
            )

            extracted_pages: list[PdfPageText] = []
            extracted_bytes = 0
            for index, page in enumerate(reader.pages):
                text = page.extract_text() or ""
                extracted_bytes += len(text.encode("utf-8"))
                if extracted_bytes > max_output_bytes:
                    raise PdfResourceLimitError(
                        "PDF_OUTPUT_LIMIT_EXCEEDED",
                        "PDF extracted text exceeds the configured output limit.",
                    )
                extracted_pages.append(PdfPageText(page_number=index + 1, text=text))
            pages = tuple(extracted_pages)

            return PdfExtractionResult(
                metadata=metadata,
                page_count=len(pages),
                pages=pages,
            )

    except EncryptedPdfError:
        raise
    except PdfResourceLimitError:
        raise
    except PdfReadError as exc:
        raise InvalidPdfError("The PDF structure could not be parsed.") from exc
    except (OSError, ValueError) as exc:
        raise InvalidPdfError("The PDF could not be extracted.") from exc


def _pdf_process_entry(
    status_pipe: Any,
    source_path: str,
    result_path: str,
    max_input_bytes: int,
    max_pages: int,
    max_output_bytes: int,
    max_memory_bytes: int,
    cpu_limit_seconds: int,
    sandbox_required: bool,
) -> None:
    phase = "sandbox"
    try:
        if sys.platform.startswith("linux"):
            apply_pdf_parser_sandbox(
                Path(source_path),
                Path(result_path),
                memory_bytes=max_memory_bytes,
                cpu_seconds=cpu_limit_seconds,
                output_bytes=max_output_bytes * 6 + 65536,
            )
        elif sandbox_required:
            raise ParserSandboxError(
                "The configured production environment requires Linux isolation."
            )
        else:
            os.environ.clear()

        phase = "parse"
        result = _extract_pdf_sync(
            Path(source_path),
            max_input_bytes=max_input_bytes,
            max_pages=max_pages,
            max_output_bytes=max_output_bytes,
        )
        payload = {
            "metadata": {
                "title": result.metadata.title,
                "author": result.metadata.author,
                "subject": result.metadata.subject,
                "creator": result.metadata.creator,
                "producer": result.metadata.producer,
            },
            "page_count": result.page_count,
            "pages": [
                {"page_number": page.page_number, "text": page.text} for page in result.pages
            ],
        }
        phase = "write_result"
        output_descriptor = os.open(result_path, os.O_WRONLY | os.O_APPEND)
        with os.fdopen(output_descriptor, "w", encoding="utf-8") as result_file:
            json.dump(payload, result_file, ensure_ascii=False)
        status_pipe.send("complete")
    except EncryptedPdfError:
        status_pipe.send("encrypted")
    except UnsupportedDocumentFormatError:
        status_pipe.send("unsupported")
    except PdfResourceLimitError as error:
        status_pipe.send(f"limit:{error.error_code}")
    except MemoryError:
        status_pipe.send("limit:PDF_MEMORY_LIMIT_EXCEEDED")
    except ParserSandboxError as error:
        status_pipe.send(f"sandbox_failed:{error}")
    except OSError as error:
        if error.errno == errno.EFBIG:
            status_pipe.send("limit:PDF_OUTPUT_LIMIT_EXCEEDED")
        else:
            status_pipe.send(f"failed:OSError:{error.errno}:{phase}")
    except InvalidPdfError:
        status_pipe.send("invalid")
    except Exception as error:
        status_pipe.send(f"failed:{type(error).__name__}")
    finally:
        status_pipe.close()


class _PdfChildStatusOutput:
    def send(self, message: str) -> None:
        sys.stdout.write(f"{message}\n")
        sys.stdout.flush()

    def close(self) -> None:
        return None


def _pdf_process_cli() -> None:
    status_output = _PdfChildStatusOutput()
    if any(key.upper() not in _PARSER_ENVIRONMENT_ALLOWLIST for key in os.environ):
        status_output.send("sandbox_failed:child-environment")
        return

    arguments = sys.argv[1:]
    if len(arguments) != 8:
        status_output.send(f"failed:argument-count-{len(arguments)}")
        return
    source_path, result_path, max_input, max_pages, max_output, max_memory, cpu_limit, required = (
        arguments
    )
    _pdf_process_entry(
        status_output,
        source_path,
        result_path,
        int(max_input),
        int(max_pages),
        int(max_output),
        int(max_memory),
        int(cpu_limit),
        required == "1",
    )


def _build_pdf_child_command(
    source_path: Path,
    result_path: Path,
    *,
    max_input_bytes: int,
    max_pages: int,
    max_output_bytes: int,
    max_memory_bytes: int,
    cpu_limit_seconds: int,
    sandbox_required: bool,
) -> list[str]:
    project_root = Path(__file__).resolve().parents[3]
    bootstrap = (
        "import sys\n"
        f"sys.path.insert(0, {str(project_root)!r})\n"
        "try:\n"
        " from backend.app.services.pdf_extraction import _pdf_process_cli\n"
        " _pdf_process_cli()\n"
        "except BaseException as error:\n"
        " sys.stdout.write('bootstrap_failed:' + type(error).__name__ + '\\n')\n"
        " sys.stdout.flush()"
    )
    return [
        sys.executable,
        "-I",
        "-c",
        bootstrap,
        str(source_path),
        str(result_path),
        str(max_input_bytes),
        str(max_pages),
        str(max_output_bytes),
        str(max_memory_bytes),
        str(cpu_limit_seconds),
        "1" if sandbox_required else "0",
    ]


def _build_pdf_child_environment() -> dict[str, str]:
    if sys.platform.startswith("linux"):
        return {"LC_CTYPE": "C.UTF-8"}
    if os.name != "nt":
        return {}
    return {key: os.environ[key] for key in _PARSER_ENVIRONMENT_ALLOWLIST if key in os.environ}


def _start_pdf_child(command: list[str]) -> _PdfChildProcess:
    return _PdfChildProcess(command)


def _run_pdf_process(
    path: Path,
    *,
    max_input_bytes: int,
    max_pages: int,
    max_output_bytes: int,
    max_memory_bytes: int = 536870912,
    cpu_limit_seconds: int = 60,
    sandbox_required: bool = False,
    timeout_seconds: float,
    execution: _ParserExecution | None = None,
) -> PdfExtractionResult:
    """Run untrusted PDF parsing in a child that can be terminated on timeout."""

    started_at = time.monotonic()
    result_directory: Path | None = None
    process: Any | None = None
    process_started = False
    primary_error: BaseException | None = None
    try:
        try:
            source_stat = path.lstat()
        except OSError as error:
            raise InvalidPdfError("The PDF source cannot be inspected.") from error
        if not stat.S_ISREG(source_stat.st_mode):
            raise InvalidPdfError("The PDF source must be a regular file.")

        result_directory = Path(tempfile.mkdtemp(prefix="forgestruct-pdf-result-"))
        result_path = result_directory / "result.json"
        result_path.touch(mode=0o600, exist_ok=False)
        command = _build_pdf_child_command(
            path,
            result_path,
            max_input_bytes=max_input_bytes,
            max_pages=max_pages,
            max_output_bytes=max_output_bytes,
            max_memory_bytes=max_memory_bytes,
            cpu_limit_seconds=cpu_limit_seconds,
            sandbox_required=sandbox_required,
        )
        if sys.platform.startswith("linux"):
            try:
                prevent_parent_process_inspection()
            except ParserSandboxError:
                raise PdfProcessingInfrastructureError(
                    "The service process could not be isolated from the PDF parser."
                ) from None
        try:
            process = _start_pdf_child(command)
            process_started = True
        except Exception:
            raise PdfProcessingInfrastructureError(
                "The isolated PDF processor could not be started."
            ) from None

        remaining_timeout = max(0.0, timeout_seconds - (time.monotonic() - started_at))
        process.join(remaining_timeout)
        if process.is_alive():
            raise PdfResourceLimitError(
                "PDF_PROCESSING_TIMEOUT",
                "PDF processing exceeded the configured time limit.",
            )

        if hasattr(signal, "SIGXCPU") and process.exitcode == -signal.SIGXCPU:
            raise PdfResourceLimitError(
                "PDF_CPU_LIMIT_EXCEEDED",
                "PDF processing exceeded the configured CPU time limit.",
            )
        if hasattr(signal, "SIGXFSZ") and process.exitcode == -signal.SIGXFSZ:
            raise PdfResourceLimitError(
                "PDF_OUTPUT_LIMIT_EXCEEDED",
                "PDF parser output exceeded the configured file-size limit.",
            )

        result_status = process.read_status()

        if time.monotonic() - started_at > timeout_seconds:
            raise PdfResourceLimitError(
                "PDF_PROCESSING_TIMEOUT",
                "PDF processing exceeded the configured time limit.",
            )
        if result_status == "encrypted":
            raise EncryptedPdfError("The PDF is encrypted and requires a password.")
        if result_status == "unsupported":
            raise UnsupportedDocumentFormatError(
                "The supplied file does not contain a PDF signature."
            )
        if result_status == "invalid":
            raise InvalidPdfError("The PDF structure could not be parsed.")
        if isinstance(result_status, str) and result_status.startswith("limit:"):
            error_code = result_status.removeprefix("limit:")
            raise PdfResourceLimitError(error_code, "PDF exceeded a configured processing limit.")
        if result_status.startswith("sandbox_failed:"):
            sandbox_reason = result_status.partition(":")[2]
            raise PdfProcessingInfrastructureError(
                "The Linux PDF parser sandbox could not be established."
            ) from RuntimeError(sandbox_reason)
        if result_status.startswith(("failed:", "bootstrap_failed:")):
            failure_type = result_status.partition(":")[2]
            raise PdfProcessingInfrastructureError(
                f"The isolated PDF processor failed safely ({failure_type})."
            )
        if result_status != "complete":
            raise PdfProcessingInfrastructureError(
                "The isolated PDF processor failed to return a result."
            )

        try:
            payload: dict[str, Any] = json.loads(result_path.read_text(encoding="utf-8"))
            metadata = PdfMetadata(**payload["metadata"])
            pages = tuple(PdfPageText(**page) for page in payload["pages"])
            return PdfExtractionResult(
                metadata=metadata,
                page_count=int(payload["page_count"]),
                pages=pages,
            )
        except (OSError, ValueError, KeyError, TypeError):
            raise PdfProcessingInfrastructureError(
                "The isolated PDF processor returned an invalid result."
            ) from None
    except BaseException as error:
        primary_error = error
        raise
    finally:
        cleanup_error: Exception | None = None
        child_alive = False
        process_handle_closed = process is None
        result_directory_cleanup_failed = False
        if process is not None:
            cleanup_error, child_alive, process_handle_closed = _cleanup_pdf_process(
                process,
                process_started,
            )
        else:
            cleanup_error = None
        if child_alive:
            if execution is None:
                _PARSER_EXECUTIONS.adopt_unowned_child(process, result_directory)
            else:
                _PARSER_EXECUTIONS.transfer_surviving_child(
                    execution,
                    process,
                    result_directory,
                )
        elif result_directory is not None:
            try:
                shutil.rmtree(result_directory)
            except Exception as error:
                cleanup_error = cleanup_error or error
                result_directory_cleanup_failed = True
        if not child_alive and (
            result_directory_cleanup_failed or (process is not None and not process_handle_closed)
        ):
            if execution is None:
                _PARSER_EXECUTIONS.adopt_unowned_cleanup_resources(
                    process,
                    result_directory,
                    process_handle_closed=process_handle_closed,
                )
            else:
                _PARSER_EXECUTIONS.transfer_cleanup_resources(
                    execution,
                    process,
                    result_directory,
                    process_handle_closed=process_handle_closed,
                )
        if cleanup_error is not None:
            if primary_error is not None:
                cleanup_detail = (
                    "The parser child remained alive after bounded termination; its result "
                    "directory was retained."
                    if child_alive
                    else "The isolated PDF processor could not clean up all resources."
                )
                primary_error.add_note(cleanup_detail)
            else:
                message = (
                    "The parser child remained alive after bounded termination; its result "
                    "directory was retained."
                    if child_alive
                    else "The isolated PDF processor could not clean up its resources."
                )
                raise PdfProcessingInfrastructureError(message) from None


def _cleanup_pdf_process(
    process: Any,
    process_started: bool,
) -> tuple[Exception | None, bool, bool]:
    cleanup_errors: list[Exception] = []
    child_alive = False
    process_handle_closed = False
    if process_started:
        try:
            child_alive = process.is_alive()
        except Exception as error:
            cleanup_errors.append(error)
            child_alive = True

        if child_alive:
            try:
                process.terminate()
            except Exception as error:
                cleanup_errors.append(error)
            try:
                process.join(timeout=_PROCESS_CLEANUP_WAIT_SECONDS)
            except Exception as error:
                cleanup_errors.append(error)
            try:
                child_alive = process.is_alive()
            except Exception as error:
                cleanup_errors.append(error)
                child_alive = True
            if child_alive:
                try:
                    process.kill()
                except Exception as error:
                    cleanup_errors.append(error)
                try:
                    process.join(timeout=_PROCESS_CLEANUP_WAIT_SECONDS)
                except Exception as error:
                    cleanup_errors.append(error)

        try:
            child_alive = process.is_alive()
        except Exception as error:
            cleanup_errors.append(error)
            child_alive = True
        if child_alive:
            cleanup_errors.insert(
                0,
                RuntimeError("Parser child remained alive after bounded termination."),
            )
        else:
            try:
                process.join(timeout=0)
            except Exception as error:
                cleanup_errors.append(error)

    if not child_alive:
        try:
            process.close()
            process_handle_closed = True
        except Exception as error:
            cleanup_errors.append(error)
    return (cleanup_errors[0] if cleanup_errors else None), child_alive, process_handle_closed


async def extract_pdf(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: PdfInputDirectory | None = None,
) -> PdfExtractionResult:
    """Extract PDF contents in a bounded child process, without blocking the event loop."""

    effective_settings = settings or get_settings()
    execution = _PARSER_EXECUTIONS.submit(
        path,
        max_input_bytes=effective_settings.processing_pdf_max_input_bytes,
        max_pages=effective_settings.processing_pdf_max_pages,
        max_output_bytes=effective_settings.processing_pdf_max_output_bytes,
        max_memory_bytes=effective_settings.processing_pdf_max_memory_bytes,
        cpu_limit_seconds=effective_settings.processing_pdf_cpu_limit_seconds,
        sandbox_required=effective_settings.app_env in {"staging", "production"},
        timeout_seconds=effective_settings.processing_pdf_timeout_seconds,
        input_directory=input_directory,
    )
    try:
        while not execution.done():
            await asyncio.sleep(_PARSER_EXECUTION_POLL_SECONDS)
        return execution.result()
    except asyncio.CancelledError as cancellation_error:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _PARSER_CANCELLATION_WAIT_SECONDS
        while not execution.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                await asyncio.sleep(min(_PARSER_EXECUTION_POLL_SECONDS, remaining))
            except asyncio.CancelledError:
                # Repeated cancellation cannot reset or extend this deadline.
                continue

        if not execution.done():
            logger.warning(
                "PDF parser execution remains active after the bounded cancellation wait",
                extra={
                    "event": "safe_failure",
                    "error_code": "PDF_PARSER_CANCELLATION_TIMEOUT",
                },
            )
            cancellation_error.add_note(
                "The PDF parser worker remains active after the bounded cancellation wait; "
                "its process resources remain owned by the process-wide execution registry."
            )
        raise
