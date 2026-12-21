from __future__ import annotations

from typing import Any

import pytest
from backend.app.services import modernization_analysis
from backend.app.services.modernization_analysis import (
    ModernizationAnalysisError,
    analyze_generated_project_files,
    build_analysis_only_plan,
)


def test_analysis_is_deterministic_and_reports_static_indicators_only() -> None:
    files = {
        "src/App.tsx": b"""// const ignored: any = "dangerouslySetInnerHTML";
const label = "eval( and any";
const data: any = input as any;
export const App = () => <main><img src="logo.svg" /></main>;
""",
        "src/other.tsx": b'export function Other() { return <img alt="" src="x" />; }',
        "public/source/original.tsx": b"const source: any = true;",
        "vite.config.ts": b"const config: any = true;",
    }

    first = analyze_generated_project_files(files)
    second = analyze_generated_project_files(files)

    assert first == second
    rules = {finding["rule_id"] for finding in first.payload["findings"]}
    assert "typescript.explicit_any_indicator.v1" in rules
    assert "accessibility.img_without_alt_attribute.v1" in rules
    assert "security.dynamic_code_execution.v1" not in rules
    assert "security.dangerous_html_sink.v1" not in rules
    assert first.payload["coverage"]["preserved_source_file_count"] == 1
    assert first.payload["claims"]["behavior_equivalence"] is False
    assert first.payload["claims"]["dependency_vulnerability_status"] == "unknown"
    assert "measured_performance" in first.payload["coverage"]["not_assessed_categories"]


def test_security_and_accessibility_indicators_are_file_hash_linked() -> None:
    result = analyze_generated_project_files(
        {
            "src/App.tsx": b"""export const App = () => (
  <div dangerouslySetInnerHTML={{ __html: "unsafe" }}>
    <img src="logo.svg" />
    <button onClick={() => eval("alert(1)")}>Go</button>
  </div>
);
"""
        }
    )

    by_rule = {finding["rule_id"]: finding for finding in result.payload["findings"]}
    assert "security.dangerous_html_sink.v1" in by_rule
    assert "security.dynamic_code_execution.v1" in by_rule
    assert "accessibility.img_without_alt_attribute.v1" in by_rule
    assert all(
        finding["evidence"]["file_sha256"] == result.payload["metrics"][0]["file_sha256"]
        for finding in result.payload["findings"]
    )
    assert by_rule["accessibility.img_without_alt_attribute.v1"]["target"]["line"] == 3


def test_analysis_marks_non_utf8_source_as_coverage_gap() -> None:
    result = analyze_generated_project_files({"src/App.tsx": b"\xff"})

    assert result.payload["findings"] == []
    assert result.payload["coverage"]["unsupported_source_file_count"] == 1
    assert "Non-UTF-8 source files were not analyzed." in result.payload["coverage"]["limitations"]


def test_analysis_only_plan_keeps_behavior_unknown_and_forbids_publication() -> None:
    analysis = analyze_generated_project_files({"src/App.tsx": b"const value: any = 1;"})
    report: dict[str, Any] = {
        "behavior_ui": {
            "evidence": [
                {
                    "evidence_id": "interaction-1",
                    "classification": "source_observed",
                    "claim": "A visible control was observed.",
                    "kind": "control",
                    "provenance": {
                        "logical_path": "index.html",
                        "locator": {"line": 7, "column": 2},
                    },
                }
            ]
        }
    }

    plan = build_analysis_only_plan(
        analysis.payload,
        lineage={"input_revision_id": "revision-1", "report_sha256": "a" * 64},
        analysis_sha256=analysis.content_sha256,
        source_report_payload=report,
    )

    assert plan["analysis_sha256"] == analysis.content_sha256
    assert plan["preservation_matrix"][0]["status"] == "unknown"
    assert plan["preservation_matrix"][0]["evidence_id"] == "interaction-1"
    assert plan["preservation_matrix"][0]["baseline_location"] == {
        "file": "index.html",
        "line": 7,
    }
    assert plan["items"][0]["approval_status"] == "not_approved"
    assert plan["items"][0]["application_status"] == "not_applied"
    assert plan["transformation_policy"]["enabled_transformations"] == []
    assert plan["publication_eligible"] is False
    assert plan["quality_claims"]["behavior_equivalence"] is False


def test_legacy_behavior_evidence_with_missing_provenance_remains_unknown() -> None:
    analysis = analyze_generated_project_files({})
    plan = build_analysis_only_plan(
        analysis.payload,
        lineage={"input_revision_id": "legacy-revision"},
        analysis_sha256=analysis.content_sha256,
        source_report_payload={
            "behavior_ui": {
                "evidence": [
                    {
                        "evidence_id": "legacy-evidence",
                        "classification": "inferred",
                        "provenance": None,
                    }
                ]
            }
        },
    )

    assert plan["preservation_matrix"] == [
        {
            "evidence_id": "legacy-evidence",
            "status": "unknown",
            "classification": "inferred",
            "behavior_claim": None,
            "kind": None,
            "baseline_location": {"file": None, "line": None},
            "limitation": "No candidate runtime preservation harness is approved in this release.",
        }
    ]


def test_analysis_refuses_inputs_beyond_existing_generation_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(modernization_analysis, "MAX_ARCHIVE_ENTRIES", 1)

    with pytest.raises(ModernizationAnalysisError, match="file count"):
        analyze_generated_project_files({"src/a.ts": b"", "src/b.ts": b""})
