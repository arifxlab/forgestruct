import hashlib
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from backend.app.services.csv_json_transformer import CsvJsonTransformationResult
from backend.app.services.transformation_engine import (
    TransformationExecutionResult,
    TransformationFormat,
)
from backend.app.services.xlsx_csv_transformation_completion import (
    XlsxCsvTransformationCompletionIntegrityError,
    _validate_output_provenance,
    _validate_transformation_output,
)
from backend.app.services.xlsx_csv_transformer import XlsxCsvTransformationResult


def build_result() -> tuple[
    XlsxCsvTransformationResult,
    TransformationExecutionResult,
    UUID,
    UUID,
]:
    content = b"value\r\n"
    source_file_asset_id = uuid4()
    source_worksheet_id = uuid4()
    transformation_output = TransformationExecutionResult(
        transformation_id="xlsx-to-csv",
        source_format=TransformationFormat.XLSX,
        target_format=TransformationFormat.CSV,
        content=content,
        output_extension=".csv",
        output_media_type="text/csv",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        provenance={
            "source_file_asset_id": str(source_file_asset_id),
            "source_worksheet_id": str(source_worksheet_id),
        },
    )
    return (
        XlsxCsvTransformationResult(
            transformation_id=uuid4(),
            csv_bytes=content,
            transformation_output=transformation_output,
        ),
        transformation_output,
        source_file_asset_id,
        source_worksheet_id,
    )


def test_completion_accepts_consistent_output_metadata_and_provenance() -> None:
    result, output, source_file_asset_id, source_worksheet_id = build_result()

    assert _validate_transformation_output(result) == (".csv", "text/csv")
    _validate_output_provenance(
        output,
        source_file_asset_id=source_file_asset_id,
        source_worksheet_id=source_worksheet_id,
    )


def test_completion_rejects_inconsistent_output_metadata() -> None:
    result, output, _, _ = build_result()
    result = replace(result, transformation_output=replace(output, size_bytes=0))

    with pytest.raises(XlsxCsvTransformationCompletionIntegrityError):
        _validate_transformation_output(result)


def test_completion_rejects_mismatched_source_provenance() -> None:
    _, output, _, source_worksheet_id = build_result()

    with pytest.raises(XlsxCsvTransformationCompletionIntegrityError):
        _validate_output_provenance(
            output,
            source_file_asset_id=uuid4(),
            source_worksheet_id=source_worksheet_id,
        )


def test_completion_accepts_csv_json_output_and_source_only_provenance() -> None:
    content = b'[{"name":"Ada"}]\n'
    source_file_asset_id = uuid4()
    output = TransformationExecutionResult(
        transformation_id="csv-to-json",
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        content=content,
        output_extension=".json",
        output_media_type="application/json",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        provenance={"source_file_asset_id": str(source_file_asset_id)},
    )
    result = CsvJsonTransformationResult(uuid4(), content, output)

    assert _validate_transformation_output(result) == (".json", "application/json")
    _validate_output_provenance(
        output,
        source_file_asset_id=source_file_asset_id,
        source_worksheet_id=None,
    )


def test_completion_rejects_csv_json_with_worksheet_provenance() -> None:
    content = b"[]\n"
    output = TransformationExecutionResult(
        transformation_id="csv-to-json",
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        content=content,
        output_extension=".json",
        output_media_type="application/json",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        provenance={
            "source_file_asset_id": str(uuid4()),
            "source_worksheet_id": str(uuid4()),
        },
    )

    with pytest.raises(XlsxCsvTransformationCompletionIntegrityError):
        _validate_output_provenance(
            output,
            source_file_asset_id=UUID(output.provenance["source_file_asset_id"]),
            source_worksheet_id=None,
        )
