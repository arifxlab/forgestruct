from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from backend.app.services.reconstruction_generation import (
    MAX_ARCHIVE_ENTRIES,
    MAX_SOURCE_FILE_BYTES,
    MAX_SOURCE_TOTAL_BYTES,
)

MODERNIZATION_ANALYZER_VERSION = "m12.7-static-indicators-v1"
MODERNIZATION_ANALYSIS_SCHEMA_VERSION = 1
_NOT_ASSESSED_CATEGORIES = (
    "semantic_duplicate_logic",
    "component_boundary_quality",
    "component_complexity_thresholds",
    "import_graph_coupling",
    "form_and_custom_widget_accessibility",
    "measured_performance",
    "dependency_advisories",
    "runtime_behavior_preservation",
)

_ELIGIBLE_SOURCE_SUFFIXES = frozenset({".js", ".jsx", ".ts", ".tsx"})
_COMMENT_AND_STRING_PATTERN = re.compile(
    r"(?s)(?P<line>//[^\r\n]*)"
    r"|(?P<block>/\*.*?\*/)"
    r"|(?P<string>'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`)"
)
_COMPONENT_PATTERN = re.compile(
    r"\b(?:function\s+[A-Z][A-Za-z0-9_$]*|"
    r"(?:const|let|var)\s+[A-Z][A-Za-z0-9_$]*\s*=)"
)
_IMPORT_PATTERN = re.compile(r"(?m)^\s*import\s+(?!\()")
_ANY_TYPE_PATTERNS = (
    re.compile(r"\b:\s*any\b"),
    re.compile(r"\bas\s+any\b"),
    re.compile(r"\bArray\s*<\s*any\s*>"),
)
_UNSAFE_PATTERNS = (
    ("dangerous_html_sink", re.compile(r"\bdangerouslySetInnerHTML\b")),
    ("dynamic_code_execution", re.compile(r"\b(?:eval\s*\(|new\s+Function\s*\()")),
    ("dom_html_sink", re.compile(r"\.(?:innerHTML|outerHTML)\s*=")),
)
_IMAGE_TAG_PATTERN = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
_ALT_ATTRIBUTE_PATTERN = re.compile(r"\balt\s*=", re.IGNORECASE)


class ModernizationAnalysisError(ValueError):
    """The generated-project source set exceeds supported analysis bounds."""


@dataclass(frozen=True, slots=True)
class ModernizationAnalysis:
    payload: dict[str, Any]
    content_sha256: str


def _mask_comments_and_strings(source: str) -> str:
    def replace(match: re.Match[str]) -> str:
        value = match.group()
        return "".join("\n" if character == "\n" else " " for character in value)

    return _COMMENT_AND_STRING_PATTERN.sub(replace, source)


def _line_for_offset(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def _finding(
    *,
    rule_id: str,
    category: str,
    path: str,
    source_sha256: str,
    line: int,
    occurrence_count: int,
    evidence_kind: str = "deterministic_observation",
) -> dict[str, Any]:
    finding_id = hashlib.sha256(
        f"{MODERNIZATION_ANALYZER_VERSION}\0{rule_id}\0{path}\0{source_sha256}\0{line}".encode()
    ).hexdigest()
    return {
        "id": finding_id,
        "rule_id": rule_id,
        "category": category,
        "classification": evidence_kind,
        "severity": "advisory",
        "target": {"file": path, "line": line},
        "evidence": {"file_sha256": source_sha256, "occurrence_count": occurrence_count},
        "limitations": [
            "Static source evidence is not runtime behavior or a quality certification."
        ],
    }


def _rule_finding(
    source: str,
    masked_source: str,
    *,
    path: str,
    source_sha256: str,
    rule_id: str,
    category: str,
    patterns: tuple[re.Pattern[str], ...],
) -> dict[str, Any] | None:
    first_offset: int | None = None
    occurrence_count = 0
    for pattern in patterns:
        for match in pattern.finditer(masked_source):
            occurrence_count += 1
            if first_offset is None or match.start() < first_offset:
                first_offset = match.start()
    if first_offset is None:
        return None
    return _finding(
        rule_id=rule_id,
        category=category,
        path=path,
        source_sha256=source_sha256,
        line=_line_for_offset(source, first_offset),
        occurrence_count=occurrence_count,
    )


def analyze_generated_project_files(files: dict[str, bytes]) -> ModernizationAnalysis:
    """Return bounded, deterministic indicators without executing or changing project files."""

    if len(files) > MAX_ARCHIVE_ENTRIES:
        raise ModernizationAnalysisError("The generated project exceeds the supported file count.")
    total_bytes = sum(len(content) for content in files.values())
    if total_bytes > MAX_SOURCE_TOTAL_BYTES + 2 * 1024 * 1024:
        raise ModernizationAnalysisError("The generated project exceeds the supported source size.")

    findings: list[dict[str, Any]] = []
    metrics: list[dict[str, Any]] = []
    eligible_files = 0
    unsupported_source_files = 0
    preserved_source_files = 0
    analyzed_bytes = 0

    for path in sorted(files):
        pure_path = PurePosixPath(path)
        content = files[path]
        if len(content) > MAX_SOURCE_FILE_BYTES:
            raise ModernizationAnalysisError("A generated-project file exceeds the supported size.")
        if path.startswith("public/source/"):
            preserved_source_files += 1
            continue
        if not path.startswith("src/") or pure_path.suffix.lower() not in _ELIGIBLE_SOURCE_SUFFIXES:
            continue
        eligible_files += 1
        analyzed_bytes += len(content)
        try:
            source = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            unsupported_source_files += 1
            continue

        source_sha256 = hashlib.sha256(content).hexdigest()
        masked_source = _mask_comments_and_strings(source)
        imports = list(_IMPORT_PATTERN.finditer(masked_source))
        components = list(_COMPONENT_PATTERN.finditer(masked_source))
        metrics.append(
            {
                "file": path,
                "file_sha256": source_sha256,
                "line_count": source.count("\n") + (1 if source else 0),
                "static_import_count": len(imports),
                "component_declaration_count": len(components),
            }
        )

        any_finding = _rule_finding(
            source,
            masked_source,
            path=path,
            source_sha256=source_sha256,
            rule_id="typescript.explicit_any_indicator.v1",
            category="typing",
            patterns=_ANY_TYPE_PATTERNS,
        )
        if any_finding is not None:
            findings.append(any_finding)

        for rule_id, pattern in _UNSAFE_PATTERNS:
            unsafe_finding = _rule_finding(
                source,
                masked_source,
                path=path,
                source_sha256=source_sha256,
                rule_id=f"security.{rule_id}.v1",
                category="security_review",
                patterns=(pattern,),
            )
            if unsafe_finding is not None:
                findings.append(unsafe_finding)

        first_missing_alt_offset: int | None = None
        missing_alt_count = 0
        for match in _IMAGE_TAG_PATTERN.finditer(source):
            if _ALT_ATTRIBUTE_PATTERN.search(match.group()) is None:
                missing_alt_count += 1
                if first_missing_alt_offset is None:
                    first_missing_alt_offset = match.start()
        if first_missing_alt_offset is not None:
            findings.append(
                _finding(
                    rule_id="accessibility.img_without_alt_attribute.v1",
                    category="accessibility_review",
                    path=path,
                    source_sha256=source_sha256,
                    line=_line_for_offset(source, first_missing_alt_offset),
                    occurrence_count=missing_alt_count,
                )
            )

    findings.sort(key=lambda item: (item["target"]["file"], item["rule_id"], item["id"]))
    metrics.sort(key=lambda item: item["file"])
    coverage = {
        "eligible_source_file_count": eligible_files,
        "analyzed_source_bytes": analyzed_bytes,
        "preserved_source_file_count": preserved_source_files,
        "unsupported_source_file_count": unsupported_source_files,
        "not_assessed_categories": list(_NOT_ASSESSED_CATEGORIES),
        "limitations": sorted(
            [
                limitation
                for condition, limitation in (
                    (
                        preserved_source_files > 0,
                        "Preserved public/source files were not analyzed.",
                    ),
                    (
                        unsupported_source_files > 0,
                        "Non-UTF-8 source files were not analyzed.",
                    ),
                    (eligible_files == 0, "No eligible generated src/ code was available."),
                )
                if condition
            ]
            + ["Not assessed: " + ", ".join(_NOT_ASSESSED_CATEGORIES) + "."]
        ),
    }
    payload: dict[str, Any] = {
        "schema_version": MODERNIZATION_ANALYSIS_SCHEMA_VERSION,
        "analyzer_version": MODERNIZATION_ANALYZER_VERSION,
        "findings": findings,
        "metrics": metrics,
        "coverage": coverage,
        "claims": {
            "behavior_equivalence": False,
            "accessibility_conformance": False,
            "security_completeness": False,
            "dependency_vulnerability_status": "unknown",
        },
    }
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True)
    digest = hashlib.sha256(serialized.encode("utf-8", errors="strict")).hexdigest()
    return ModernizationAnalysis(payload=payload, content_sha256=digest)


def build_analysis_only_plan(
    analysis_payload: dict[str, Any],
    *,
    lineage: dict[str, str],
    analysis_sha256: str,
    source_report_payload: dict[str, Any],
) -> dict[str, Any]:
    """Build a reviewable plan while automatic transforms have no approved bounds."""

    behavior_ui = source_report_payload.get("behavior_ui", {})
    behavior_evidence = (
        behavior_ui.get("evidence", [])
        if isinstance(behavior_ui, dict) and isinstance(behavior_ui.get("evidence", []), list)
        else []
    )
    behavior_matrix = []
    for item in behavior_evidence:
        if not isinstance(item, dict) or item.get("evidence_id") is None:
            continue
        provenance = item.get("provenance")
        provenance = provenance if isinstance(provenance, dict) else {}
        locator = provenance.get("locator")
        locator = locator if isinstance(locator, dict) else {}
        behavior_matrix.append(
            {
                "evidence_id": str(item["evidence_id"]),
                "status": "unknown",
                "classification": item.get("classification", "unknown"),
                "behavior_claim": item.get("claim"),
                "kind": item.get("kind"),
                "baseline_location": {
                    "file": provenance.get("logical_path"),
                    "line": locator.get("line"),
                },
                "limitation": (
                    "No candidate runtime preservation harness is approved in this release."
                ),
            }
        )
    if not behavior_matrix:
        behavior_matrix.append(
            {
                "evidence_id": None,
                "status": "unknown",
                "classification": "unknown",
                "limitation": (
                    "No structured behavior evidence was available for a preservation case."
                ),
            }
        )

    items = []
    for finding in analysis_payload["findings"]:
        finding_id = finding["id"]
        category = finding["category"]
        items.append(
            {
                "change_id": hashlib.sha256(finding_id.encode()).hexdigest(),
                "target": finding["target"],
                "problem": f"Review the deterministic {category} indicator.",
                "proposed_improvement": (
                    "Assess the evidence and define a bounded change in a future approved plan."
                ),
                "finding_ids": [finding_id],
                "evidence": finding["evidence"],
                "expected_benefit": (
                    "Potential improvement is unmeasured and requires human review."
                ),
                "behavior_risks": [
                    "Unknown until a change and preservation check are explicitly defined."
                ],
                "required_validation": [
                    "generated_project_security",
                    "generated_project_typecheck",
                    "generated_project_build",
                ],
                "confidence": "unavailable",
                "approval_status": "not_approved",
                "application_status": "not_applied",
            }
        )

    return {
        "schema_version": 1,
        "plan_version": 1,
        "lineage": lineage,
        "analysis_sha256": analysis_sha256,
        "items": items,
        "preservation_matrix": behavior_matrix,
        "transformation_policy": {
            "mode": "analysis_only",
            "enabled_transformations": [],
            "reason": (
                "Transformation bounds and behavior-preservation fixtures are not established."
            ),
        },
        "limitations": sorted(
            set(analysis_payload["coverage"]["limitations"])
            | {"No candidate code was generated, transformed, or behavior-validated."}
        ),
        "publication_eligible": False,
        "quality_claims": {
            "behavior_equivalence": False,
            "modernization_success": False,
        },
    }
