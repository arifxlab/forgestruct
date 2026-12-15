import pytest
from backend.app.services.transformation_engine import (
    DuplicateTransformationError,
    InvalidTransformationFormatError,
    InvalidTransformationOutputError,
    TransformationDefinition,
    TransformationInput,
    TransformationRegistry,
    UnsupportedTransformationError,
)


def build_registry() -> TransformationRegistry:
    return TransformationRegistry(
        [
            TransformationDefinition(
                identifier="xlsx-to-csv",
                source_format="xlsx",
                target_format="csv",
                output_extension=".csv",
                output_media_type="text/csv",
                handler=lambda request: request.payload,
            )
        ]
    )


def test_registry_discovers_capability_and_plans_supported_formats() -> None:
    registry = build_registry()

    capabilities = registry.capabilities(source_format="xlsx")
    plan = registry.plan(source_format="xlsx", target_format="csv")

    assert len(capabilities) == 1
    assert capabilities[0].identifier == "xlsx-to-csv"
    assert plan.capability == capabilities[0]


def test_registry_rejects_duplicate_transformation_identifiers() -> None:
    registry = build_registry()
    capability = registry.capabilities()[0]

    with pytest.raises(DuplicateTransformationError):
        registry.register(
            TransformationDefinition(
                identifier=capability.identifier,
                source_format=capability.source_format,
                target_format=capability.target_format,
                output_extension=capability.output_extension,
                output_media_type=capability.output_media_type,
                handler=lambda request: request.payload,
            )
        )


def test_registry_rejects_unsupported_transformations() -> None:
    with pytest.raises(UnsupportedTransformationError):
        build_registry().plan(source_format="xlsx", target_format="pdf")


def test_registry_rejects_invalid_input_format() -> None:
    with pytest.raises(InvalidTransformationFormatError):
        build_registry().plan(source_format="not-a-format", target_format="csv")


def test_execution_returns_output_metadata_and_provenance() -> None:
    registry = build_registry()
    plan = registry.plan(source_format="xlsx", target_format="csv")
    request = TransformationInput(
        source_format="xlsx",
        target_format="csv",
        payload=b"converted",
        provenance={"source_file_asset_id": "source-1"},
    )

    result = registry.execute(plan, request)

    assert result.content == b"converted"
    assert result.output_media_type == "text/csv"
    assert result.output_extension == ".csv"
    assert result.size_bytes == len(result.content)
    assert len(result.sha256) == 64
    assert result.provenance == {
        "source_file_asset_id": "source-1",
        "transformation_id": "xlsx-to-csv",
        "source_format": "xlsx",
        "target_format": "csv",
    }


def test_execution_rejects_format_mismatch_and_non_byte_output() -> None:
    registry = build_registry()
    plan = registry.plan(source_format="xlsx", target_format="csv")

    with pytest.raises(InvalidTransformationFormatError):
        registry.execute(
            plan,
            TransformationInput(
                source_format="csv",
                target_format="csv",
                payload=b"input",
            ),
        )

    invalid_registry = TransformationRegistry(
        [
            TransformationDefinition(
                identifier="bad-output",
                source_format="xlsx",
                target_format="csv",
                output_extension=".csv",
                output_media_type="text/csv",
                handler=lambda request: "not bytes",
            )
        ]
    )
    with pytest.raises(InvalidTransformationOutputError):
        invalid_registry.execute(
            invalid_registry.plan(source_format="xlsx", target_format="csv"),
            TransformationInput(
                source_format="xlsx",
                target_format="csv",
                payload=b"input",
            ),
        )
