from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_planning import (
    MAX_OUTPUT_JSON_BYTES,
    ReconstructionPlanningError,
    ReconstructionPlanningLimitError,
    build_reconstruction_plan,
    normalize_output_path,
    validate_reconstruction_plan,
)

_MANIFEST_SHA256 = "a" * 64
_JOB_ID = "22222222-2222-4222-8222-222222222222"
_REPORT_ID = "33333333-3333-4333-8333-333333333333"


def _evidence(
    evidence_id: str,
    *,
    kind: str,
    path: str,
    classification: str = "source_observed",
    supports: list[str] | None = None,
    details: dict[str, object] | None = None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "evidence_id": evidence_id,
        "kind": kind,
        "claim": f"Observed {kind} in {path}.",
        "classification": classification,
        "evidence_basis": "A bounded static source finding.",
        "confidence": "high" if classification == "source_observed" else "medium",
        "coverage": "high",
        "provenance": {
            "file_asset_id": "11111111-1111-4111-8111-111111111111",
            "source_path": "site.zip",
            "source_entry_path": path,
            "logical_path": path,
            "source_sha256": "b" * 64,
            "locator": {"line": 1, "column": 1},
        },
    }
    if details is not None:
        item["details"] = details
    if supports:
        item["supports"] = supports
    return item


def make_report(evidence: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "schema_version": 1,
        "manifest_sha256": _MANIFEST_SHA256,
        "classification": {"category": "static_web", "limitations": []},
        "sources": [],
        "entries": [
            {
                "file_asset_id": "11111111-1111-4111-8111-111111111111",
                "source_path": "site.zip",
                "role": "primary",
                "source_entry_path": "index.html",
                "logical_path": "index.html",
                "size_bytes": 64,
                "sha256": "b" * 64,
                "file_type": "html",
            },
            {
                "file_asset_id": "11111111-1111-4111-8111-111111111111",
                "source_path": "site.zip",
                "role": "primary",
                "source_entry_path": "about.html",
                "logical_path": "about.html",
                "size_bytes": 32,
                "sha256": "c" * 64,
                "file_type": "html",
            },
            {
                "file_asset_id": "11111111-1111-4111-8111-111111111111",
                "source_path": "site.zip",
                "role": "primary",
                "source_entry_path": "assets/logo.svg",
                "logical_path": "assets/logo.svg",
                "size_bytes": 20,
                "sha256": "d" * 64,
                "file_type": "image",
            },
        ],
        "references": [
            {
                "source_path": "site.zip",
                "from_path": "index.html",
                "kind": "html_href",
                "value": "about.html",
                "status": "resolved",
                "target_path": "about.html",
            },
            {
                "source_path": "site.zip",
                "from_path": "index.html",
                "kind": "html_src",
                "value": "missing.png",
                "status": "unresolved",
                "target_path": "missing.png",
            },
        ],
        "dependencies": [
            {
                "source_path": "site.zip",
                "manifest_path": "package.json",
                "field": "dependencies",
                "name": "existing-library",
                "declared_version": "^1.0.0",
                "value_redacted": False,
            }
        ],
        "limitations": ["A source limitation."],
        "findings": [{"code": "LOCAL_REFERENCE_UNRESOLVED", "path": "index.html"}],
        "behavior_ui": {
            "schema_version": 1,
            "analyzer_version": "test-analyzer",
            "source_manifest_sha256": _MANIFEST_SHA256,
            "evidence": evidence or [],
            "limitations": [],
            "coverage": {"label": "partial"},
        },
    }


def make_plan(
    report: dict[str, object],
    *,
    strategy: ReconstructionStrategy | str = ReconstructionStrategy.FAITHFUL,
    planner_version: str = "m12.4.3",
    plan_schema_version: int = 1,
    target_configuration: dict[str, object] | None = None,
):
    return build_reconstruction_plan(
        report,
        job_id=_JOB_ID,
        source_manifest_sha256=_MANIFEST_SHA256,
        analysis_report_id=_REPORT_ID,
        analysis_report_revision=2,
        analysis_report_sha256=canonical_artifact_sha256(report),
        strategy=strategy,
        planner_version=planner_version,
        plan_schema_version=plan_schema_version,
        target_configuration=target_configuration,
    )


def evidence_fixture() -> list[dict[str, object]]:
    return [
        _evidence("ev_001", kind="html_element", path="index.html", details={"tag": "main"}),
        _evidence(
            "ev_002",
            kind="interactive_control",
            path="index.html",
            details={"tag": "button", "type": "submit"},
        ),
        _evidence(
            "ev_003",
            kind="form_flow_inference",
            path="index.html",
            classification="inferred",
            supports=["ev_002"],
        ),
        _evidence(
            "ev_004",
            kind="unsupported_behavior",
            path="about.html",
            classification="unknown",
        ),
        _evidence("ev_005", kind="html_element", path="index.html", details={"tag": "nav"}),
        _evidence("ev_006", kind="html_element", path="about.html", details={"tag": "nav"}),
    ]


def test_plan_is_repeatable_and_contains_deterministic_lineage_and_hash() -> None:
    report = make_report(evidence_fixture())
    first = make_plan(report)
    second = make_plan(report)

    assert first.payload == second.payload
    assert first.canonical_payload == second.canonical_payload
    assert first.plan_id == second.plan_id
    assert first.content_sha256 == second.content_sha256
    assert first.content_sha256 == canonical_artifact_sha256(first.payload)
    assert first.payload["plan_id"] == first.plan_id
    assert first.payload["lineage"] == {
        "planner_version": "m12.4.3",
        "plan_schema_version": 1,
        "job_id": _JOB_ID,
        "source_manifest_sha256": _MANIFEST_SHA256,
        "analysis_report_id": _REPORT_ID,
        "analysis_report_revision": 2,
        "analysis_report_sha256": canonical_artifact_sha256(report),
        "strategy": "faithful",
        "target_configuration": {
            "framework": "react",
            "language": "typescript",
            "build_tool": "vite",
        },
    }


def test_planner_and_schema_versions_and_target_configuration_change_hash_domain() -> None:
    report = make_report(evidence_fixture())
    baseline = make_plan(report)
    new_planner = make_plan(report, planner_version="m12.4.4")
    new_schema = make_plan(report, plan_schema_version=2)
    new_target = make_plan(
        report,
        target_configuration={
            "framework": "react",
            "language": "typescript",
            "build_tool": "vite",
            "strict_types": True,
        },
    )

    assert (
        len(
            {
                baseline.content_sha256,
                new_planner.content_sha256,
                new_schema.content_sha256,
                new_target.content_sha256,
            }
        )
        == 4
    )
    assert len({baseline.plan_id, new_planner.plan_id, new_schema.plan_id, new_target.plan_id}) == 4


def test_faithful_and_modernization_plans_differ_without_dropping_evidence_coverage() -> None:
    report = make_report(evidence_fixture())
    faithful = make_plan(report, strategy=ReconstructionStrategy.FAITHFUL)
    modernized = make_plan(report, strategy=ReconstructionStrategy.MODERNIZATION)

    assert faithful.payload["lineage"]["strategy"] == "faithful"
    assert modernized.payload["lineage"]["strategy"] == "modernization"
    assert (
        faithful.payload["architecture"]["strategy_tradeoff"]
        != modernized.payload["architecture"]["strategy_tradeoff"]
    )
    faithful_coverage = sorted(
        (
            item["evidence_refs"],
            item["requirement_status"],
            item["coverage_status"],
        )
        for item in faithful.payload["behavior_coverage"]
    )
    modernization_coverage = sorted(
        (
            item["evidence_refs"],
            item["requirement_status"],
            item["coverage_status"],
        )
        for item in modernized.payload["behavior_coverage"]
    )
    assert faithful_coverage == modernization_coverage
    assert {item["evidence_id"] for item in faithful.payload["decisions"]} == {
        item["evidence_id"] for item in modernized.payload["decisions"]
    }
    faithful_paths = {item["output_path"] for item in faithful.payload["files"]}
    modernized_paths = {item["output_path"] for item in modernized.payload["files"]}
    assert "src/components/nav-region.tsx" not in faithful_paths
    assert "src/components/nav-region.tsx" in modernized_paths
    assert any(
        item["status"] == "inferred_modernization_candidate"
        and item["component_refs"]
        and item["rationale"]
        and item["expected_benefit"]
        and item["tradeoff"]
        for item in modernized.payload["strategy_decisions"]["structural_deviations"]
    )


def test_plan_maps_pages_components_assets_dependencies_and_unverified_behavior() -> None:
    plan = make_plan(make_report(evidence_fixture())).payload

    assert {page["source_path"] for page in plan["pages"]} == {"index.html", "about.html"}
    assert any(component["name"] == "MainRegion" for component in plan["components"])
    assert plan["assets"][0]["destination_path"] == "public/assets/logo.svg"
    assert plan["dependencies"]["source_declared"][0]["name"] == "existing-library"
    assert plan["dependencies"]["source_declared"][0]["decision"] == "review_before_adoption"
    assert plan["routes"][0]["target_path"] == "about.html"
    assert plan["behavior_state"]["runtime_behavior_verified"] is False
    assert plan["verification"]["build_checks"] == "not_performed"
    assert plan["verification"]["browser_checks"] == "not_performed"
    assert any(item["code"] == "RUNTIME_BEHAVIOR_UNVERIFIED" for item in plan["unknowns"])
    assert any(item["code"] == "SOURCE_REFERENCE_UNRESOLVED" for item in plan["limitations"])
    assert all(item["status"] == "planned" for item in plan["tasks"])
    assert all(
        item["requiredness"] in {"required", "optional", "inferred"} for item in plan["files"]
    )


def test_empty_evidence_produces_an_explicitly_incomplete_plan() -> None:
    plan = make_plan(make_report()).payload

    assert plan["decisions"] == []
    assert plan["source_summary"]["evidence_status"] == "insufficient"
    assert any(item["code"] == "NO_BEHAVIOR_EVIDENCE" for item in plan["limitations"])
    assert plan["pages"]
    assert plan["behavior_coverage"] == []


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/absolute/file.tsx",
        "\\\\server\\share\\file.tsx",
        "C:/project/file.tsx",
        "src/../outside.tsx",
        "src\\outside.tsx",
        "src/NUL.tsx",
        "src/trailing./file.tsx",
        "src/file.tsx\n",
        "src/directory/",
    ],
)
def test_output_path_normalizer_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(ReconstructionPlanningError):
        normalize_output_path(path)


def test_output_path_normalizer_collapses_redundant_separators_and_dot_segments() -> None:
    assert normalize_output_path("src//pages/./Home.tsx") == "src/pages/Home.tsx"


def test_report_lineage_hash_manifest_and_enriched_revision_are_verified() -> None:
    report = make_report(evidence_fixture())
    arguments: dict[str, Any] = {
        "job_id": _JOB_ID,
        "source_manifest_sha256": _MANIFEST_SHA256,
        "analysis_report_id": _REPORT_ID,
        "analysis_report_revision": 2,
        "analysis_report_sha256": canonical_artifact_sha256(report),
        "strategy": ReconstructionStrategy.FAITHFUL,
    }
    with pytest.raises(ReconstructionPlanningError, match="content hash"):
        build_reconstruction_plan(report, **{**arguments, "analysis_report_sha256": "0" * 64})
    with pytest.raises(ReconstructionPlanningError, match="source manifest"):
        build_reconstruction_plan(report, **{**arguments, "source_manifest_sha256": "f" * 64})
    with pytest.raises(ReconstructionPlanningError, match="enriched report revision"):
        build_reconstruction_plan(report, **{**arguments, "analysis_report_revision": 1})


@pytest.mark.parametrize(
    "evidence",
    [
        [
            _evidence("duplicate", kind="x", path="index.html"),
            _evidence("duplicate", kind="y", path="index.html"),
        ],
        [
            _evidence("orphan", kind="x", path="index.html", supports=["missing"]),
        ],
        [{"kind": "no-id", "classification": "source_observed", "claim": "missing id"}],
    ],
)
def test_malformed_and_dangling_evidence_links_are_rejected(
    evidence: list[dict[str, object]],
) -> None:
    with pytest.raises(ReconstructionPlanningError):
        make_plan(make_report(evidence))


def test_evidence_cannot_support_itself() -> None:
    self_referential = _evidence(
        "ev_self", kind="source_clue", path="index.html", supports=["ev_self"]
    )
    with pytest.raises(ReconstructionPlanningError, match="conflicting support links"):
        make_plan(make_report([self_referential]))


def test_planner_rejects_unsafe_source_entry_paths() -> None:
    report = make_report(evidence_fixture())
    report["entries"][0]["logical_path"] = "../escape.html"

    with pytest.raises(ReconstructionPlanningError, match="traverse"):
        make_plan(report)


def test_planner_rejects_duplicate_source_entry_paths() -> None:
    report = make_report(evidence_fixture())
    report["entries"][1]["logical_path"] = "index.html"

    with pytest.raises(ReconstructionPlanningError, match="Source entry paths must be unique"):
        make_plan(report)


def test_plan_validator_rejects_duplicate_and_conflicting_file_assignments() -> None:
    plan = make_plan(make_report(evidence_fixture())).payload
    duplicate = deepcopy(plan)
    duplicate_file = deepcopy(duplicate["files"][0])
    duplicate_file["file_id"] = "another-file"
    duplicate["files"].append(duplicate_file)
    with pytest.raises(ReconstructionPlanningError, match="unique"):
        validate_reconstruction_plan(duplicate)

    conflicting = deepcopy(plan)
    conflicting_file = deepcopy(conflicting["files"][0])
    conflicting_file["file_id"] = "conflicting-file"
    conflicting_file["category"] = "different_assignment"
    conflicting["files"].append(conflicting_file)
    with pytest.raises(ReconstructionPlanningError, match="Conflicting assignments"):
        validate_reconstruction_plan(conflicting)


def test_plan_validator_rejects_dangling_evidence_file_and_task_links() -> None:
    plan = make_plan(make_report(evidence_fixture())).payload
    dangling_evidence = deepcopy(plan)
    dangling_evidence["tasks"][0]["evidence_refs"] = ["not-in-report"]
    with pytest.raises(ReconstructionPlanningError, match="dangling evidence"):
        validate_reconstruction_plan(dangling_evidence)

    dangling_file = deepcopy(plan)
    dangling_file["files"][0]["depends_on"] = ["src/missing.tsx"]
    with pytest.raises(ReconstructionPlanningError, match="dependency"):
        validate_reconstruction_plan(dangling_file)

    dangling_task = deepcopy(plan)
    dangling_task["tasks"][1]["depends_on"] = ["missing-task"]
    with pytest.raises(ReconstructionPlanningError, match="dangling or self"):
        validate_reconstruction_plan(dangling_task)


def test_plan_validator_rejects_cyclic_and_noncanonical_task_order() -> None:
    plan = make_plan(make_report()).payload
    cyclic = deepcopy(plan)
    first_id = cyclic["tasks"][0]["task_id"]
    second_id = cyclic["tasks"][1]["task_id"]
    cyclic["tasks"][0]["depends_on"] = [second_id]
    cyclic["tasks"][1]["depends_on"] = [first_id]
    with pytest.raises(ReconstructionPlanningError, match="cycle"):
        validate_reconstruction_plan(cyclic)

    unordered = deepcopy(plan)
    unordered["tasks"].reverse()
    with pytest.raises(ReconstructionPlanningError, match="topological order"):
        validate_reconstruction_plan(unordered)

    cyclic_files = deepcopy(plan)
    cyclic_files["files"][0]["depends_on"] = [cyclic_files["files"][1]["output_path"]]
    cyclic_files["files"][1]["depends_on"] = [cyclic_files["files"][0]["output_path"]]
    with pytest.raises(ReconstructionPlanningError, match="File dependencies contain a cycle"):
        validate_reconstruction_plan(cyclic_files)


def test_planner_bounds_input_and_output(monkeypatch: pytest.MonkeyPatch) -> None:
    oversized = make_report()
    oversized["large_value"] = "x" * (5 * 1024 * 1024 + 1)
    with pytest.raises(ReconstructionPlanningLimitError, match="size limit"):
        make_plan(oversized)

    with monkeypatch.context() as limit_patch:
        limit_patch.setattr("backend.app.services.reconstruction_planning.MAX_EVIDENCE_ITEMS", 2)
        with pytest.raises(ReconstructionPlanningLimitError, match="evidence limit"):
            make_plan(make_report(evidence_fixture()))

    monkeypatch.setattr("backend.app.services.reconstruction_planning.MAX_OUTPUT_JSON_BYTES", 1024)
    with pytest.raises(ReconstructionPlanningLimitError, match="output size limit"):
        make_plan(make_report(evidence_fixture()))


def test_plan_payload_and_file_blueprint_have_deterministic_order() -> None:
    plan = make_plan(make_report(evidence_fixture())).payload
    paths = [item["output_path"] for item in plan["files"]]
    task_ids = [item["task_id"] for item in plan["tasks"]]

    assert paths == sorted(paths, key=lambda value: (value.casefold(), value))
    assert len(paths) == len(set(path.casefold() for path in paths))
    assert len(task_ids) == len(set(task_ids))
    validate_reconstruction_plan(plan)


def test_default_output_limit_is_a_positive_bound() -> None:
    assert MAX_OUTPUT_JSON_BYTES > 0
