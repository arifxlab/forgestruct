from backend.app.main import app
from backend.app.models.enums import ModernizationOutcome


def test_modernization_routes_are_present_in_openapi() -> None:
    paths = app.openapi()["paths"]

    assert set(paths["/projects/{project_id}/modernization-runs"]) == {"get", "post"}
    assert set(paths["/projects/{project_id}/modernization-runs/{run_id}"]) == {"get"}
    assert set(paths["/projects/{project_id}/modernization-runs/{run_id}/plan"]) == {"get"}
    assert set(paths["/projects/{project_id}/modernization-runs/{run_id}/cancel"]) == {"post"}


def test_modernization_response_advertises_only_supported_outcomes() -> None:
    schemas = app.openapi()["components"]["schemas"]
    outcome_schema = schemas["ModernizationRunResponse"]["properties"]["outcome"]

    outcome_refs = {item["$ref"] for item in outcome_schema["anyOf"] if "$ref" in item}
    assert outcome_refs == {"#/components/schemas/ModernizationOutcome"}
    assert schemas["ModernizationOutcome"]["enum"] == [
        "analysis_only",
        "failure",
        "canceled",
    ]
    assert {outcome.value for outcome in ModernizationOutcome} == {
        "analysis_only",
        "failure",
        "canceled",
    }
