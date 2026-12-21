from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.services.modernization_analysis import (
    analyze_generated_project_files,
    build_analysis_only_plan,
)

CORPUS_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "modernization" / "m12.7-v1" / "corpus.json"
)


def test_versioned_synthetic_benchmark_cases_match_expected_findings() -> None:
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))

    assert corpus["corpus_version"] == "m12.7-v1"
    assert "synthetic" in corpus["provenance"]
    assert corpus["acceptance_thresholds"]["comparative_quality_claims_enabled"] is False
    development_cases = [case for case in corpus["cases"] if case["split"] == "development"]
    held_out_cases = [case for case in corpus["cases"] if case["split"] == "held_out"]
    assert development_cases
    assert held_out_cases

    for case in development_cases:
        files = {path: content.encode("utf-8") for path, content in case["files"].items()}
        first = analyze_generated_project_files(files)
        second = analyze_generated_project_files(files)
        assert first == second, case["case_id"]
        assert {finding["rule_id"] for finding in first.payload["findings"]} == set(
            case["expected_rule_ids"]
        ), case["case_id"]

        evidence: list[dict[str, Any]] = [
            {
                "evidence_id": "ev_synthetic",
                "classification": "source_observed",
                "claim": "A visible control was observed.",
                "kind": "control",
                "provenance": {
                    "logical_path": "index.html",
                    "locator": {"line": 1, "column": 1},
                },
            }
        ]
        plan = build_analysis_only_plan(
            first.payload,
            lineage={"input_revision_id": "fixture-revision"},
            analysis_sha256=first.content_sha256,
            source_report_payload={"behavior_ui": {"evidence": evidence}},
        )
        assert plan["preservation_matrix"][0]["status"] == case["expected_preservation"]
        assert plan["publication_eligible"] is False
        assert plan["quality_claims"]["behavior_equivalence"] is False
