import pytest
from backend.app.services.csv_json_transformer import (
    CsvJsonMalformedInputError,
    CsvJsonResourceLimitError,
    serialize_csv_as_json,
)
from backend.app.services.transformation_engine import (
    TransformationFormat,
    TransformationInput,
)
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY


def test_csv_to_json_preserves_header_order_and_string_values() -> None:
    result = serialize_csv_as_json(b"name,amount\r\nAda,001\r\n")

    assert result == b'[{"name":"Ada","amount":"001"}]\n'


def test_csv_to_json_supports_bom_and_explicit_delimiter() -> None:
    result = serialize_csv_as_json(
        "\ufeffname;city\nZoë;München\n".encode("utf-8"),
        delimiter=";",
    )

    assert result == '[{"name":"Zoë","city":"München"}]\n'.encode()


def test_csv_to_json_without_header_returns_arrays() -> None:
    assert serialize_csv_as_json(b"a,b\n1,2\n", has_header=False) == b'[["a","b"],["1","2"]]\n'


@pytest.mark.parametrize(
    "payload",
    [b'"unfinished', b"a,b\n1\n", b"name,name\nAda,Byron\n", b",value\n1,2\n"],
)
def test_csv_to_json_rejects_malformed_or_ambiguous_csv(payload: bytes) -> None:
    with pytest.raises(CsvJsonMalformedInputError):
        serialize_csv_as_json(payload)


def test_csv_to_json_rejects_unsupported_encoding_and_delimiter() -> None:
    with pytest.raises(CsvJsonMalformedInputError, match="encoding"):
        serialize_csv_as_json(b"name\nAda\n", encoding="latin-1")
    with pytest.raises(CsvJsonMalformedInputError, match="delimiter"):
        serialize_csv_as_json(b"name\nAda\n", delimiter="\n")
    with pytest.raises(CsvJsonMalformedInputError):
        serialize_csv_as_json(b"\xff")


def test_csv_to_json_enforces_resource_limits() -> None:
    with pytest.raises(CsvJsonResourceLimitError):
        serialize_csv_as_json(b"name\nAda\n", max_output_bytes=4)
    with pytest.raises(CsvJsonResourceLimitError):
        serialize_csv_as_json(b"a\nb\n", has_header=False, max_rows=1)


def test_csv_to_json_is_registered_in_the_shared_transformation_registry() -> None:
    capability = XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
    )
    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        transformation_id="csv-to-json",
    )
    result = XLSX_CSV_TRANSFORMATION_REGISTRY.execute(
        plan,
        TransformationInput(
            source_format=TransformationFormat.CSV,
            target_format=TransformationFormat.JSON,
            payload=b"column\nvalue\n",
            options={
                "encoding": "utf-8-sig",
                "delimiter": ",",
                "has_header": True,
                "max_output_bytes": 1024,
                "max_rows": 10,
                "max_cells": 10,
            },
        ),
    )

    assert [item.identifier for item in capability] == ["csv-to-json"]
    assert capability[0].output_extension == ".json"
    assert result.content == b'[{"column":"value"}]\n'
    assert result.sha256
