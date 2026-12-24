import asyncio
import hashlib
import json
import sys
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core.config import Settings
from backend.app.models.xlsx_extraction import XlsxExtractionCell, XlsxExtractionWorksheet
from backend.app.services import transformation_process
from backend.app.services.csv_json_transformer import (
    CSV_TO_JSON_TRANSFORMATION_ID,
    CsvJsonMalformedInputError,
    CsvJsonResourceLimitError,
)
from backend.app.services.json_csv_transformer import JSON_TO_CSV_TRANSFORMATION_ID
from backend.app.services.processing_operation_executor import (
    ProcessingFailureDisposition,
    _classify_failure,
)
from backend.app.services.transformation_adapters import (
    CSV_TO_HTML_TRANSFORMATION_ID,
    CSV_TO_XLSX_TRANSFORMATION_ID,
    JSON_TO_HTML_TRANSFORMATION_ID,
    JSON_TO_XLSX_TRANSFORMATION_ID,
    XLSX_TO_JSON_TRANSFORMATION_ID,
    PersistedWorkbook,
    PersistedWorksheet,
)
from backend.app.services.transformation_engine import (
    TransformationFormat,
    TransformationInput,
    TransformationPlan,
)
from backend.app.services.transformation_process import (
    TransformationProcessInfrastructureError,
    TransformationProcessOverloadedError,
    TransformationProcessResourceLimitError,
    execute_transformation_in_sandbox,
    shutdown_transformation_process_executions,
    start_transformation_process_executions,
)
from backend.app.services.xlsx_csv_transformer import (
    XLSX_CSV_TRANSFORMATION_REGISTRY,
    XLSX_TO_CSV_TRANSFORMATION_ID,
    PersistedXlsxWorksheet,
)

_MAXIMUM_OUTPUT_BYTES = 1_048_576


@pytest.fixture(autouse=True)
def open_transformation_process_admission() -> None:
    start_transformation_process_executions()


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "testing",
        "processing_transformation_max_input_bytes": 4_194_304,
        "processing_transformation_max_memory_bytes": 536_870_912,
        "processing_transformation_cpu_limit_seconds": 30,
        "processing_transformation_timeout_seconds": 10.0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _xlsx_records() -> tuple[XlsxExtractionWorksheet, list[XlsxExtractionCell]]:
    worksheet = XlsxExtractionWorksheet(
        id=uuid4(),
        extraction_id=uuid4(),
        ordinal=0,
        name="Sheet1",
        visibility="visible",
        min_row=1,
        max_row=1,
        min_column=1,
        max_column=1,
    )
    cell = XlsxExtractionCell(
        id=uuid4(),
        worksheet_id=worksheet.id,
        row_index=1,
        column_index=1,
        coordinate="A1",
        value_type="string",
        value="safe",
        formula=None,
        cached_value_type=None,
        cached_value=None,
    )
    return worksheet, [cell]


def _case(transformation_id: str) -> tuple[TransformationPlan, TransformationInput]:
    capabilities = {
        capability.identifier: capability
        for capability in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
    }
    capability = capabilities[transformation_id]
    common_options: dict[str, object] = {
        "encoding": "utf-8",
        "delimiter": ",",
        "has_header": True,
        "include_header": True,
        "max_input_bytes": 1_048_576,
        "max_output_bytes": _MAXIMUM_OUTPUT_BYTES,
        "max_rows": 100,
        "max_columns": 32,
        "max_cells": 1_000,
        "max_cell_bytes": 4_096,
        "max_depth": 64,
    }

    if transformation_id in {
        CSV_TO_JSON_TRANSFORMATION_ID,
        CSV_TO_XLSX_TRANSFORMATION_ID,
        CSV_TO_HTML_TRANSFORMATION_ID,
    }:
        payload: object = b"name,value\nAda,1\n"
    elif transformation_id in {
        JSON_TO_CSV_TRANSFORMATION_ID,
        JSON_TO_XLSX_TRANSFORMATION_ID,
        JSON_TO_HTML_TRANSFORMATION_ID,
    }:
        payload = b'[{"name":"Ada","value":1}]'
    else:
        worksheet, cells = _xlsx_records()
        if transformation_id == XLSX_TO_CSV_TRANSFORMATION_ID:
            payload = PersistedXlsxWorksheet(worksheet=worksheet, cells=cells)
        else:
            payload = PersistedWorkbook(
                extraction_title="Synthetic workbook",
                extraction_creator="test",
                date_system="1900",
                worksheets=[PersistedWorksheet(worksheet=worksheet, cells=cells)],
            )

    options = dict(common_options)
    if transformation_id == CSV_TO_JSON_TRANSFORMATION_ID:
        options.pop("max_columns")
        options.pop("max_cell_bytes")
        options.pop("max_depth")
        options.pop("include_header")
        options.pop("max_input_bytes")
    elif transformation_id == JSON_TO_CSV_TRANSFORMATION_ID:
        options.pop("has_header")
    elif transformation_id in {CSV_TO_XLSX_TRANSFORMATION_ID, JSON_TO_XLSX_TRANSFORMATION_ID}:
        options.pop("has_header")
        options.pop("include_header")
    elif transformation_id in {XLSX_TO_JSON_TRANSFORMATION_ID, XLSX_TO_CSV_TRANSFORMATION_ID}:
        options = {"max_output_bytes": _MAXIMUM_OUTPUT_BYTES}
    elif transformation_id == JSON_TO_HTML_TRANSFORMATION_ID:
        options.pop("delimiter")
        options.pop("has_header")
        options.pop("include_header")
        options.pop("max_rows")
        options.pop("max_columns")
        options.pop("max_cells")
        options.pop("max_cell_bytes")
    elif transformation_id == CSV_TO_HTML_TRANSFORMATION_ID:
        options.pop("include_header")
        options.pop("max_input_bytes")
        options.pop("max_depth")

    request = TransformationInput(
        source_format=capability.source_format,
        target_format=capability.target_format,
        payload=payload,
        options=options,
        provenance={"source_sha256": "a" * 64},
    )
    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format=capability.source_format,
        target_format=capability.target_format,
        transformation_id=transformation_id,
    )
    return plan, request


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "transformation_id",
    [
        CSV_TO_JSON_TRANSFORMATION_ID,
        JSON_TO_CSV_TRANSFORMATION_ID,
        CSV_TO_XLSX_TRANSFORMATION_ID,
        JSON_TO_XLSX_TRANSFORMATION_ID,
        XLSX_TO_JSON_TRANSFORMATION_ID,
        JSON_TO_HTML_TRANSFORMATION_ID,
        CSV_TO_HTML_TRANSFORMATION_ID,
        XLSX_TO_CSV_TRANSFORMATION_ID,
    ],
)
async def test_all_registered_transformation_families_execute_in_child_process(
    transformation_id: str,
) -> None:
    plan, request = _case(transformation_id)

    result = await execute_transformation_in_sandbox(plan, request, settings=_settings())

    assert result.transformation_id == transformation_id
    assert result.content
    assert len(result.content) <= _MAXIMUM_OUTPUT_BYTES
    assert len(result.sha256) == 64
    assert result.sha256 == hashlib.sha256(result.content).hexdigest()
    if transformation_id in {CSV_TO_XLSX_TRANSFORMATION_ID, JSON_TO_XLSX_TRANSFORMATION_ID}:
        assert result.content.startswith(b"PK")
    elif transformation_id in {JSON_TO_HTML_TRANSFORMATION_ID, CSV_TO_HTML_TRANSFORMATION_ID}:
        assert result.content.startswith(b"<!doctype html>")
    elif transformation_id == XLSX_TO_JSON_TRANSFORMATION_ID:
        assert json.loads(result.content)["worksheets"][0]["cells"][0]["value"] == "safe"
    elif transformation_id == CSV_TO_JSON_TRANSFORMATION_ID:
        assert json.loads(result.content) == [{"name": "Ada", "value": "1"}]


@pytest.mark.asyncio
async def test_transformation_child_preserves_malformed_input_classification() -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)
    malformed = TransformationInput(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        payload=b"name,name\nAda,1\n",
        options=request.options,
        provenance=request.provenance,
    )

    with pytest.raises(CsvJsonMalformedInputError, match="malformed or incompatible"):
        await execute_transformation_in_sandbox(plan, malformed, settings=_settings())


@pytest.mark.asyncio
async def test_transformation_output_limit_is_reported_as_resource_failure() -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)
    limited = TransformationInput(
        source_format=request.source_format,
        target_format=request.target_format,
        payload=request.payload,
        options={**request.options, "max_output_bytes": 1},
        provenance=request.provenance,
    )

    with pytest.raises(CsvJsonResourceLimitError):
        await execute_transformation_in_sandbox(plan, limited, settings=_settings())


def test_transformation_process_failures_are_classified_for_retry_and_limits() -> None:
    overloaded = _classify_failure(TransformationProcessOverloadedError("at capacity"))
    infrastructure = _classify_failure(
        TransformationProcessInfrastructureError("sandbox unavailable")
    )
    resource_limit = _classify_failure(TransformationProcessResourceLimitError("cpu limit"))

    assert overloaded[0] == ProcessingFailureDisposition.RETRYABLE
    assert overloaded[1] == "TRANSFORMATION_PROCESS_OVERLOADED"
    assert infrastructure[0] == ProcessingFailureDisposition.RETRYABLE
    assert infrastructure[1] == "TRANSFORMATION_PROCESS_INFRASTRUCTURE_ERROR"
    assert resource_limit[0] == ProcessingFailureDisposition.PERMANENT
    assert resource_limit[1] == "TRANSFORMATION_PROCESS_RESOURCE_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_transfer_limit_rejects_input_before_starting_a_child() -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)

    with pytest.raises(
        TransformationProcessResourceLimitError,
        match="process-transfer input",
    ):
        await execute_transformation_in_sandbox(
            plan,
            request,
            settings=_settings(processing_transformation_max_input_bytes=1),
        )


@pytest.mark.asyncio
async def test_cancelled_transformation_terminates_and_reaps_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)
    started = tmp_path / "started"
    completed = tmp_path / "completed"
    script = (
        "import pathlib,sys,time; "
        "pathlib.Path(sys.argv[1]).write_text('started'); time.sleep(0.5); "
        "pathlib.Path(sys.argv[2]).write_text('completed')"
    )
    monkeypatch.setattr(
        transformation_process,
        "build_parser_command",
        lambda *_args, **_kwargs: [sys.executable, "-c", script, str(started), str(completed)],
    )
    start_transformation_process_executions()
    execution = asyncio.create_task(
        execute_transformation_in_sandbox(plan, request, settings=_settings())
    )
    for _ in range(200):
        if started.is_file():
            break
        await asyncio.sleep(0.01)
    assert started.is_file()
    execution.cancel()
    with pytest.raises(asyncio.CancelledError):
        await execution
    await asyncio.sleep(0.6)
    assert not completed.exists()


@pytest.mark.asyncio
async def test_wall_clock_timeout_terminates_and_reaps_child(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)
    started = tmp_path / "timeout-started"
    completed = tmp_path / "timeout-completed"
    script = (
        "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text('started'); "
        "time.sleep(0.5); pathlib.Path(sys.argv[2]).write_text('completed')"
    )
    monkeypatch.setattr(
        transformation_process,
        "build_parser_command",
        lambda *_args, **_kwargs: [sys.executable, "-c", script, str(started), str(completed)],
    )

    with pytest.raises(TransformationProcessResourceLimitError, match="wall-clock"):
        await execute_transformation_in_sandbox(
            plan,
            request,
            settings=_settings(processing_transformation_timeout_seconds=0.1),
        )

    assert started.is_file()
    await asyncio.sleep(0.6)
    assert not completed.exists()


@pytest.mark.asyncio
async def test_process_admission_is_bounded_and_shutdown_cancels_children(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    plan, request = _case(CSV_TO_JSON_TRANSFORMATION_ID)
    started: list[Path] = []
    barrier = threading.Event()
    completed = tmp_path / "completed"
    script = (
        "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text('started'); time.sleep(30)"
    )

    def command_factory(_module: str, _entry: str, arguments: list[str]) -> list[str]:
        marker = tmp_path / f"child-{len(started)}"
        started.append(marker)
        if len(started) == 2:
            barrier.set()
        return [sys.executable, "-c", script, str(marker), str(completed)]

    monkeypatch.setattr(transformation_process, "build_parser_command", command_factory)
    start_transformation_process_executions()
    first = asyncio.create_task(
        execute_transformation_in_sandbox(plan, request, settings=_settings())
    )
    second = asyncio.create_task(
        execute_transformation_in_sandbox(plan, request, settings=_settings())
    )
    assert await asyncio.to_thread(barrier.wait, 2)
    with pytest.raises(TransformationProcessOverloadedError):
        await execute_transformation_in_sandbox(plan, request, settings=_settings())

    remaining = await shutdown_transformation_process_executions(timeout_seconds=3)
    assert remaining == 0
    for task in (first, second):
        with pytest.raises(
            TransformationProcessInfrastructureError,
            match="stopped during worker shutdown",
        ):
            await task

    start_transformation_process_executions()
