from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import sys
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any

from backend.app.core.config import Settings
from backend.app.models.xlsx_extraction import XlsxExtractionCell, XlsxExtractionWorksheet
from backend.app.services.parser_process import (
    ParserProcessCancelled,
    ParserProcessError,
    ParserProcessTimeout,
    build_parser_command,
    run_parser_process,
)
from backend.app.services.parser_sandbox import (
    ParserSandboxError,
    prevent_parent_process_inspection,
    set_parent_death_signal,
)
from backend.app.services.transformation_engine import (
    TransformationExecutionResult,
    TransformationFormat,
    TransformationInput,
    TransformationPlan,
)

_MAX_CONCURRENT_TRANSFORMATIONS = 2
_EXIT_CSV_JSON_MALFORMED = 20
_EXIT_CSV_JSON_LIMIT = 21
_EXIT_JSON_CSV_MALFORMED = 22
_EXIT_JSON_CSV_LIMIT = 23
_EXIT_ADAPTER_MALFORMED = 24
_EXIT_ADAPTER_LIMIT = 25
_EXIT_XLSX_INTEGRITY = 26
_EXIT_XLSX_LIMIT = 27
_EXIT_UNSUPPORTED = 28
_EXIT_INVALID_OUTPUT = 29
_EXIT_SANDBOX = 30
_EXIT_OUTPUT_LIMIT = 31
_EXIT_MEMORY_LIMIT = 32
_EXIT_INTERNAL = 33


class TransformationProcessError(RuntimeError):
    """Base error for isolated transformation execution."""


class TransformationProcessOverloadedError(TransformationProcessError):
    """Raised when all bounded transformation process slots are occupied."""


class TransformationProcessInfrastructureError(TransformationProcessError):
    """Raised when a transformation child cannot run or return trustworthy output."""


class TransformationProcessResourceLimitError(TransformationProcessError):
    """Raised when an isolated transformation exceeds an operating-system limit."""


_ADMISSION = threading.BoundedSemaphore(_MAX_CONCURRENT_TRANSFORMATIONS)
_EXECUTOR = ThreadPoolExecutor(
    max_workers=_MAX_CONCURRENT_TRANSFORMATIONS,
    thread_name_prefix="forgestruct-transformation",
)
_STATE_LOCK = threading.RLock()
_ACTIVE: dict[Future[TransformationExecutionResult], threading.Event] = {}
_ACCEPTING = True


def _entity_payload(entity: object, fields: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(entity, name) for name in fields}


def _worksheet_payload(worksheet: object) -> dict[str, Any]:
    return _entity_payload(
        worksheet,
        (
            "ordinal",
            "name",
            "visibility",
            "min_row",
            "max_row",
            "min_column",
            "max_column",
        ),
    )


def _cell_payload(cell: object) -> dict[str, Any]:
    return _entity_payload(
        cell,
        (
            "row_index",
            "column_index",
            "value_type",
            "value",
            "cached_value_type",
            "cached_value",
        ),
    )


def _payload_document(payload: object) -> tuple[str, bytes | dict[str, Any]]:
    if isinstance(payload, bytes):
        return "bytes", payload

    from backend.app.services.transformation_adapters import PersistedWorkbook
    from backend.app.services.xlsx_csv_transformer import PersistedXlsxWorksheet

    if isinstance(payload, PersistedXlsxWorksheet):
        return (
            "xlsx_worksheet",
            {
                "worksheet": _worksheet_payload(payload.worksheet),
                "cells": [_cell_payload(cell) for cell in payload.cells],
            },
        )
    if isinstance(payload, PersistedWorkbook):
        return (
            "xlsx_workbook",
            {
                "extraction_title": payload.extraction_title,
                "extraction_creator": payload.extraction_creator,
                "date_system": payload.date_system,
                "worksheets": [
                    {
                        "worksheet": _worksheet_payload(item.worksheet),
                        "cells": [_cell_payload(cell) for cell in item.cells],
                    }
                    for item in payload.worksheets
                ],
            },
        )
    raise TransformationProcessInfrastructureError(
        "The transformation input cannot be transferred to an isolated child."
    )


def _json_bytes(value: object, max_bytes: int) -> bytes:
    try:
        encoder = json.JSONEncoder(
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        encoded = bytearray()
        for chunk in encoder.iterencode(value):
            chunk_bytes = chunk.encode("utf-8")
            if len(encoded) + len(chunk_bytes) > max_bytes:
                raise TransformationProcessResourceLimitError(
                    "Transformation process-transfer input exceeds its configured limit."
                )
            encoded.extend(chunk_bytes)
        return bytes(encoded)
    except (TypeError, UnicodeError, ValueError) as error:
        raise TransformationProcessInfrastructureError(
            "The transformation request is not valid bounded JSON."
        ) from error


def _format_name(value: TransformationFormat | str) -> str:
    return value.value if isinstance(value, TransformationFormat) else value


def _write_private_file(path: Path, content: bytes) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        target.write(content)


def _max_output_bytes(settings: Settings, request: TransformationInput) -> int:
    value = request.options.get("max_output_bytes")
    if type(value) is not int or value <= 0:
        raise TransformationProcessInfrastructureError(
            "The transformation has no valid output-size limit."
        )
    if (
        request.source_format == TransformationFormat.XLSX
        or request.target_format == TransformationFormat.XLSX
    ):
        configured_maximum = settings.processing_xlsx_max_output_bytes
    else:
        configured_maximum = settings.processing_csv_max_output_bytes
    configured_maximum = min(
        configured_maximum,
        settings.processing_transformation_max_output_bytes,
    )
    return min(value, configured_maximum)


def _process_transformation(
    plan: TransformationPlan,
    request: TransformationInput,
    *,
    settings: Settings,
    cancellation: threading.Event,
) -> TransformationExecutionResult:
    if sys.platform.startswith("linux"):
        try:
            prevent_parent_process_inspection()
        except ParserSandboxError as error:
            raise TransformationProcessInfrastructureError(
                "The service process could not be isolated from the transformation child."
            ) from error

    maximum_output_bytes = _max_output_bytes(settings, request)
    payload_kind, payload = _payload_document(request.payload)
    envelope = {
        "transformation_id": plan.capability.identifier,
        "source_format": _format_name(request.source_format),
        "target_format": _format_name(request.target_format),
        "options": {
            **request.options,
            "max_output_bytes": maximum_output_bytes,
        },
        "provenance": dict(request.provenance),
        "payload_kind": payload_kind,
    }
    request_bytes = _json_bytes(
        envelope,
        settings.processing_transformation_max_input_bytes,
    )
    if payload_kind == "bytes":
        if not isinstance(payload, bytes):
            raise TransformationProcessInfrastructureError(
                "The transformation byte payload could not be serialized."
            )
        payload_bytes = payload
        input_limit = (
            settings.processing_xlsx_max_input_bytes
            if request.source_format == TransformationFormat.XLSX
            else settings.processing_csv_max_input_bytes
        )
    else:
        payload_bytes = _json_bytes(
            payload,
            settings.processing_transformation_max_input_bytes,
        )
        input_limit = settings.processing_transformation_max_input_bytes
    if len(request_bytes) + len(payload_bytes) > settings.processing_transformation_max_input_bytes:
        raise TransformationProcessResourceLimitError(
            "Transformation input exceeds the configured process-transfer limit."
        )
    if len(payload_bytes) > input_limit:
        raise TransformationProcessResourceLimitError(
            "Transformation input exceeds its configured source-size limit."
        )

    required = settings.app_env in {"staging", "production"}
    try:
        with tempfile.TemporaryDirectory(prefix="forgestruct-transformation-") as temporary:
            working_directory = Path(temporary)
            request_path = working_directory / "request.json"
            payload_name = "payload.bin" if payload_kind == "bytes" else "payload.json"
            payload_path = working_directory / payload_name
            result_path = working_directory / "result.bin"
            scratch_path = working_directory / "scratch"
            scratch_path.mkdir(mode=0o700)
            _write_private_file(request_path, request_bytes)
            _write_private_file(payload_path, payload_bytes)
            _write_private_file(result_path, b"")
            command = build_parser_command(
                "backend.app.services.transformation_process",
                "_transformation_process_cli",
                [
                    str(request_path),
                    str(payload_path),
                    str(result_path),
                    str(scratch_path),
                    str(settings.processing_transformation_max_memory_bytes),
                    str(settings.processing_transformation_cpu_limit_seconds),
                    str(maximum_output_bytes),
                    str(
                        max(
                            settings.processing_transformation_max_input_bytes,
                            maximum_output_bytes,
                        )
                    ),
                    str(settings.processing_transformation_max_input_bytes),
                    "1" if required else "0",
                ],
            )
            try:
                exit_code = run_parser_process(
                    command,
                    timeout_seconds=settings.processing_transformation_timeout_seconds,
                    cancellation=cancellation,
                    cwd=working_directory,
                )
            except ParserProcessTimeout as error:
                raise TransformationProcessResourceLimitError(
                    "Transformation exceeded its wall-clock time limit."
                ) from error
            except ParserProcessCancelled as error:
                raise TransformationProcessInfrastructureError(
                    "Transformation was stopped during worker shutdown."
                ) from error
            except ParserProcessError as error:
                raise TransformationProcessInfrastructureError(
                    "The isolated transformation process could not start or finish safely."
                ) from error

            cpu_signal = getattr(signal, "SIGXCPU", None)
            if cpu_signal is not None and exit_code == -cpu_signal:
                raise TransformationProcessResourceLimitError(
                    "Transformation exceeded its operating-system CPU limit."
                )
            file_size_signal = getattr(signal, "SIGXFSZ", None)
            if (
                file_size_signal is not None and exit_code == -file_size_signal
            ) or exit_code == _EXIT_OUTPUT_LIMIT:
                raise TransformationProcessResourceLimitError(
                    "Transformation output exceeded its operating-system size limit."
                )
            kill_signal = getattr(signal, "SIGKILL", None)
            if (kill_signal is not None and exit_code == -kill_signal) or (
                exit_code == _EXIT_MEMORY_LIMIT
            ):
                raise TransformationProcessResourceLimitError(
                    "Transformation exceeded its operating-system memory limit."
                )
            if exit_code != 0:
                _raise_child_error(exit_code)

            result_stat = result_path.lstat()
            if not stat.S_ISREG(result_stat.st_mode) or result_stat.st_size > maximum_output_bytes:
                raise TransformationProcessResourceLimitError(
                    "Transformation output exceeded its configured size limit."
                )
            content = result_path.read_bytes()
            if len(content) != result_stat.st_size or len(content) > maximum_output_bytes:
                raise TransformationProcessInfrastructureError(
                    "The isolated transformation returned an invalid output file."
                )
    except (TransformationProcessError, TransformationProcessResourceLimitError):
        raise
    except (OSError, ValueError) as error:
        if _is_transformation_domain_error(error):
            raise
        raise TransformationProcessInfrastructureError(
            "The isolated transformation could not manage its temporary files."
        ) from error

    from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY

    try:
        return XLSX_CSV_TRANSFORMATION_REGISTRY.result_from_content(plan, request, content)
    except Exception as error:
        raise TransformationProcessInfrastructureError(
            "The isolated transformation output failed validation."
        ) from error


def _raise_child_error(exit_code: int) -> None:
    from backend.app.services.csv_json_transformer import (
        CsvJsonMalformedInputError,
        CsvJsonResourceLimitError,
    )
    from backend.app.services.json_csv_transformer import (
        JsonCsvMalformedInputError,
        JsonCsvResourceLimitError,
    )
    from backend.app.services.transformation_adapters import (
        TransformationAdapterError,
        TransformationAdapterResourceLimitError,
    )
    from backend.app.services.transformation_engine import (
        InvalidTransformationOutputError,
        UnsupportedTransformationError,
    )
    from backend.app.services.xlsx_csv_transformer import (
        XlsxCsvTransformationIntegrityError,
        XlsxCsvTransformationResourceLimitError,
    )

    errors: dict[int, tuple[type[Exception], str]] = {
        _EXIT_CSV_JSON_MALFORMED: (
            CsvJsonMalformedInputError,
            "CSV input is malformed or incompatible with the selected transformation.",
        ),
        _EXIT_CSV_JSON_LIMIT: (
            CsvJsonResourceLimitError,
            "CSV or generated JSON exceeded a configured transformation limit.",
        ),
        _EXIT_JSON_CSV_MALFORMED: (
            JsonCsvMalformedInputError,
            "JSON input is malformed or incompatible with the selected transformation.",
        ),
        _EXIT_JSON_CSV_LIMIT: (
            JsonCsvResourceLimitError,
            "JSON or generated CSV exceeded a configured transformation limit.",
        ),
        _EXIT_ADAPTER_MALFORMED: (
            TransformationAdapterError,
            "Transformation input is malformed or incompatible with the selected format.",
        ),
        _EXIT_ADAPTER_LIMIT: (
            TransformationAdapterResourceLimitError,
            "Transformation input or output exceeded a configured limit.",
        ),
        _EXIT_XLSX_INTEGRITY: (
            XlsxCsvTransformationIntegrityError,
            "Persisted XLSX transformation data failed integrity validation.",
        ),
        _EXIT_XLSX_LIMIT: (
            XlsxCsvTransformationResourceLimitError,
            "XLSX transformation output exceeded a configured limit.",
        ),
        _EXIT_UNSUPPORTED: (
            UnsupportedTransformationError,
            "The transformation is not supported by the registered execution plan.",
        ),
        _EXIT_INVALID_OUTPUT: (
            InvalidTransformationOutputError,
            "Transformation handler returned an unsupported output type.",
        ),
        _EXIT_SANDBOX: (
            TransformationProcessInfrastructureError,
            "The required Linux transformation sandbox could not be established.",
        ),
        _EXIT_INTERNAL: (
            TransformationProcessInfrastructureError,
            "The isolated transformation process failed unexpectedly.",
        ),
    }
    exception = errors.get(exit_code)
    if exception is None:
        raise TransformationProcessInfrastructureError(
            "The isolated transformation process exited unsuccessfully."
        )
    error_type, message = exception
    raise error_type(message)


def _is_transformation_domain_error(error: Exception) -> bool:
    from backend.app.services.csv_json_transformer import (
        CsvJsonMalformedInputError,
        CsvJsonResourceLimitError,
    )
    from backend.app.services.json_csv_transformer import (
        JsonCsvMalformedInputError,
        JsonCsvResourceLimitError,
    )
    from backend.app.services.transformation_adapters import (
        TransformationAdapterError,
        TransformationAdapterResourceLimitError,
    )
    from backend.app.services.transformation_engine import (
        InvalidTransformationOutputError,
        UnsupportedTransformationError,
    )
    from backend.app.services.xlsx_csv_transformer import (
        XlsxCsvTransformationIntegrityError,
        XlsxCsvTransformationResourceLimitError,
    )

    return isinstance(
        error,
        (
            CsvJsonMalformedInputError,
            CsvJsonResourceLimitError,
            JsonCsvMalformedInputError,
            JsonCsvResourceLimitError,
            TransformationAdapterError,
            TransformationAdapterResourceLimitError,
            InvalidTransformationOutputError,
            UnsupportedTransformationError,
            XlsxCsvTransformationIntegrityError,
            XlsxCsvTransformationResourceLimitError,
        ),
    )


def _serialize_worksheet_payload(
    worksheet_data: object,
    cells_data: object,
) -> tuple[XlsxExtractionWorksheet, list[XlsxExtractionCell]]:
    if not isinstance(worksheet_data, dict) or not isinstance(cells_data, list):
        raise ValueError("Invalid persisted worksheet input.")
    worksheet = XlsxExtractionWorksheet(**worksheet_data)
    cells = [XlsxExtractionCell(**cell) for cell in cells_data if isinstance(cell, dict)]
    if len(cells) != len(cells_data):
        raise ValueError("Invalid persisted worksheet cell input.")
    return worksheet, cells


def _decode_payload(payload_kind: object, payload_path: Path) -> object:
    if payload_kind == "bytes":
        return payload_path.read_bytes()

    from backend.app.services.transformation_adapters import PersistedWorkbook, PersistedWorksheet
    from backend.app.services.xlsx_csv_transformer import PersistedXlsxWorksheet

    payload_data = _read_json(payload_path)
    if not isinstance(payload_data, dict):
        raise ValueError("Invalid structured transformation payload.")
    if payload_kind == "xlsx_worksheet" and set(payload_data) == {"worksheet", "cells"}:
        worksheet, cells = _serialize_worksheet_payload(
            payload_data["worksheet"],
            payload_data["cells"],
        )
        return PersistedXlsxWorksheet(worksheet=worksheet, cells=cells)
    if payload_kind == "xlsx_workbook" and set(payload_data) == {
        "extraction_title",
        "extraction_creator",
        "date_system",
        "worksheets",
    }:
        worksheets_data = payload_data["worksheets"]
        if not isinstance(worksheets_data, list):
            raise ValueError("Invalid persisted workbook worksheets.")
        worksheets: list[PersistedWorksheet] = []
        for item in worksheets_data:
            if not isinstance(item, dict) or set(item) != {"worksheet", "cells"}:
                raise ValueError("Invalid persisted workbook worksheet.")
            worksheet, cells = _serialize_worksheet_payload(item["worksheet"], item["cells"])
            worksheets.append(PersistedWorksheet(worksheet=worksheet, cells=cells))
        return PersistedWorkbook(
            extraction_title=payload_data["extraction_title"],
            extraction_creator=payload_data["extraction_creator"],
            date_system=payload_data["date_system"],
            worksheets=worksheets,
        )
    raise ValueError("Transformation payload kind does not match its data.")


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Unsupported JSON constant: {value}")


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)


def _transformation_process_cli() -> None:
    set_parent_death_signal()
    arguments = sys.argv[1:]
    if len(arguments) != 10:
        raise SystemExit(_EXIT_INTERNAL)
    (
        request_path,
        payload_path,
        result_path,
        scratch_path,
        memory_bytes,
        cpu_seconds,
        output_bytes,
        file_size_bytes,
        input_bytes,
        required,
    ) = arguments

    from backend.app.services.parser_sandbox import (
        ParserSandboxError,
        apply_transformation_sandbox,
    )
    from backend.app.services.transformation_engine import (
        InvalidTransformationOutputError,
        TransformationFormat,
        TransformationInput,
        UnsupportedTransformationError,
    )

    try:
        from backend.app.services.csv_json_transformer import (
            CsvJsonMalformedInputError,
            CsvJsonResourceLimitError,
        )
        from backend.app.services.json_csv_transformer import (
            JsonCsvMalformedInputError,
            JsonCsvResourceLimitError,
        )
        from backend.app.services.transformation_adapters import (
            TransformationAdapterError,
            TransformationAdapterResourceLimitError,
        )
        from backend.app.services.xlsx_csv_transformer import (
            XLSX_CSV_TRANSFORMATION_REGISTRY,
            XlsxCsvTransformationIntegrityError,
            XlsxCsvTransformationResourceLimitError,
        )

        request_file = Path(request_path)
        payload_file = Path(payload_path)
        result_file = Path(result_path)
        scratch_directory = Path(scratch_path)
        max_input_bytes = int(input_bytes)
        if sys.platform.startswith("linux"):
            apply_transformation_sandbox(
                (request_file, payload_file),
                result_file,
                scratch_directory,
                memory_bytes=int(memory_bytes),
                cpu_seconds=int(cpu_seconds),
                output_bytes=int(output_bytes),
                file_size_bytes=int(file_size_bytes),
            )
        elif required == "1":
            raise ParserSandboxError("The configured environment requires Linux isolation.")
        os.environ["TMPDIR"] = str(scratch_directory)
        tempfile.tempdir = str(scratch_directory)
        request_stat = request_file.stat()
        payload_stat = payload_file.stat()
        if request_stat.st_size + payload_stat.st_size > max_input_bytes:
            raise SystemExit(_EXIT_ADAPTER_LIMIT)
        request_data = _read_json(request_file)
        if not isinstance(request_data, dict) or set(request_data) != {
            "transformation_id",
            "source_format",
            "target_format",
            "options",
            "provenance",
            "payload_kind",
        }:
            raise ValueError("Invalid transformation request envelope.")
        if (
            not isinstance(request_data["transformation_id"], str)
            or not isinstance(request_data["source_format"], str)
            or not isinstance(request_data["target_format"], str)
            or not isinstance(request_data["options"], dict)
            or not isinstance(request_data["provenance"], dict)
            or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in request_data["provenance"].items()
            )
        ):
            raise ValueError("Invalid transformation request values.")
        source_format = TransformationFormat(request_data["source_format"])
        target_format = TransformationFormat(request_data["target_format"])
        payload = _decode_payload(request_data["payload_kind"], payload_file)
        request = TransformationInput(
            source_format=source_format,
            target_format=target_format,
            payload=payload,
            options=request_data["options"],
            provenance=request_data["provenance"],
        )
        plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
            source_format=source_format,
            target_format=target_format,
            transformation_id=request_data["transformation_id"],
        )
        content = plan.transformation.execute(request)
        if not isinstance(content, bytes):
            raise InvalidTransformationOutputError("Transformation output must be bytes.")
        if len(content) > int(output_bytes):
            raise SystemExit(_EXIT_OUTPUT_LIMIT)
        descriptor = os.open(result_file, os.O_WRONLY | os.O_TRUNC)
        with os.fdopen(descriptor, "wb") as output_file:
            output_file.write(content)
    except (CsvJsonMalformedInputError, JsonCsvMalformedInputError):
        raise SystemExit(
            _EXIT_CSV_JSON_MALFORMED
            if (
                source_format == TransformationFormat.CSV
                and target_format == TransformationFormat.JSON
            )
            else _EXIT_JSON_CSV_MALFORMED
        ) from None
    except (CsvJsonResourceLimitError, JsonCsvResourceLimitError):
        raise SystemExit(
            _EXIT_CSV_JSON_LIMIT
            if (
                source_format == TransformationFormat.CSV
                and target_format == TransformationFormat.JSON
            )
            else _EXIT_JSON_CSV_LIMIT
        ) from None
    except TransformationAdapterResourceLimitError:
        raise SystemExit(_EXIT_ADAPTER_LIMIT) from None
    except TransformationAdapterError:
        raise SystemExit(_EXIT_ADAPTER_MALFORMED) from None
    except XlsxCsvTransformationResourceLimitError:
        raise SystemExit(_EXIT_XLSX_LIMIT) from None
    except XlsxCsvTransformationIntegrityError:
        raise SystemExit(_EXIT_XLSX_INTEGRITY) from None
    except UnsupportedTransformationError:
        raise SystemExit(_EXIT_UNSUPPORTED) from None
    except InvalidTransformationOutputError:
        raise SystemExit(_EXIT_INVALID_OUTPUT) from None
    except ParserSandboxError:
        raise SystemExit(_EXIT_SANDBOX) from None
    except MemoryError:
        raise SystemExit(_EXIT_MEMORY_LIMIT) from None
    except OSError as error:
        raise SystemExit(
            _EXIT_OUTPUT_LIMIT if error.errno == getattr(os, "EFBIG", 27) else _EXIT_INTERNAL
        ) from None
    except Exception:
        raise SystemExit(_EXIT_INTERNAL) from None


def _release_process_slot(future: Future[TransformationExecutionResult]) -> None:
    with _STATE_LOCK:
        _ACTIVE.pop(future, None)
    _ADMISSION.release()


def _consume_future_result(future: asyncio.Future[TransformationExecutionResult]) -> None:
    if future.cancelled():
        return
    with suppress(BaseException):
        future.exception()


async def execute_transformation_in_sandbox(
    plan: TransformationPlan,
    request: TransformationInput,
    *,
    settings: Settings,
) -> TransformationExecutionResult:
    """Run one registered conversion in a bounded child using the shared parser sandbox."""

    cancellation = threading.Event()
    with _STATE_LOCK:
        if not _ACCEPTING:
            raise TransformationProcessInfrastructureError(
                "Transformation process admission is closed for shutdown."
            )
        if not _ADMISSION.acquire(blocking=False):
            raise TransformationProcessOverloadedError(
                "All isolated transformation process slots are currently occupied."
            )
        try:
            future = _EXECUTOR.submit(
                _process_transformation,
                plan,
                request,
                settings=settings,
                cancellation=cancellation,
            )
            _ACTIVE[future] = cancellation
        except BaseException:
            _ADMISSION.release()
            raise

    future.add_done_callback(_release_process_slot)
    loop = asyncio.get_running_loop()
    wrapped_future = asyncio.wrap_future(future, loop=loop)
    wrapped_future.add_done_callback(_consume_future_result)
    try:
        return await asyncio.shield(wrapped_future)
    except asyncio.CancelledError:
        cancellation.set()
        with suppress(BaseException):
            await asyncio.shield(wrapped_future)
        raise


def start_transformation_process_executions() -> None:
    """Reopen transformation process admission after a clean service restart."""

    global _ACCEPTING
    with _STATE_LOCK:
        if not _ACCEPTING and _ACTIVE:
            raise RuntimeError("Transformation children remain active after shutdown.")
        _ACCEPTING = True


async def shutdown_transformation_process_executions(timeout_seconds: float = 5.0) -> int:
    """Stop admission, cancel active transformations, and wait for child reaping."""

    global _ACCEPTING
    with _STATE_LOCK:
        _ACCEPTING = False
        active = tuple(_ACTIVE.items())
    for _future, cancellation in active:
        cancellation.set()
    if not active:
        return 0
    wrapped = [asyncio.wrap_future(future) for future, _event in active]
    try:
        await asyncio.wait_for(
            asyncio.gather(*wrapped, return_exceptions=True),
            timeout=max(0.0, timeout_seconds),
        )
    except TimeoutError:
        with _STATE_LOCK:
            return len(_ACTIVE)
    return 0
