import pytest
from backend.app.services.json_csv_transformer import (
    JsonCsvMalformedInputError,
    JsonCsvResourceLimitError,
    serialize_json_as_csv,
)


def test_json_array_of_objects_uses_first_seen_fields_and_blank_missing_or_null_values() -> None:
    payload = (
        b'[{"first":"Ada","nested":{"z":2,"a":1},"nullable":null},{"second":true,"first":"=1+1"}]'
    )

    result = serialize_json_as_csv(payload)

    assert result == (b'first,nested,nullable,second\nAda,"{""a"":1,""z"":2}",,\n\'=1+1,,,true\n')


def test_json_csv_supports_bom_aware_encoding_custom_delimiter_and_optional_header() -> None:
    result = serialize_json_as_csv(
        b'\xef\xbb\xbf[{"name":"Zo\xc3\xab","value":null}]',
        delimiter=";",
        include_header=False,
    )

    assert result == "Zoë;\n".encode()


def test_empty_json_array_produces_empty_csv() -> None:
    assert serialize_json_as_csv(b"[]") == b""


@pytest.mark.parametrize(
    "payload",
    [
        b'{"name":"Ada"}',
        b"[1,2]",
        b'[{"name":1,"name":2}]',
        b"[NaN]",
        b'[{"name":"unterminated}]',
        b"\xff",
    ],
)
def test_invalid_or_unsupported_json_is_rejected(payload: bytes) -> None:
    with pytest.raises(JsonCsvMalformedInputError):
        serialize_json_as_csv(payload)


@pytest.mark.parametrize(
    ("payload", "limits"),
    [
        (b"[]", {"max_input_bytes": 1}),
        (b'[{"a":1},{"b":2}]', {"max_rows": 1}),
        (b'[{"a":1,"b":2}]', {"max_columns": 1}),
        (b'[{"a":1},{"b":2}]', {"max_cells": 1}),
        (b'[{"a":"large"}]', {"max_cell_bytes": 2}),
        (b'[{"a":"large"}]', {"max_output_bytes": 2}),
        (b'[{"a":{"b":1}}]', {"max_depth": 1}),
    ],
)
def test_json_csv_resource_limits_are_enforced(payload: bytes, limits: dict[str, int]) -> None:
    with pytest.raises(JsonCsvResourceLimitError):
        serialize_json_as_csv(payload, **limits)


def test_empty_object_rows_with_no_fields_emit_no_untyped_csv_columns() -> None:
    assert serialize_json_as_csv(b"[{},{}]") == b""
