"""Deterministic, evidence-backed reconstruction planning."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.reconstruction_artifact_hashing import (
    DEFAULT_CANONICALIZATION_VERSION,
    DEFAULT_PAYLOAD_SCHEMA_VERSION,
    canonical_artifact_bytes,
    canonical_artifact_sha256,
)

PLANNER_VERSION = "m12.4.3"
PLAN_SCHEMA_VERSION = 1
TARGET_CONFIGURATION: dict[str, object] = {
    "framework": "react",
    "language": "typescript",
    "build_tool": "vite",
}
MAX_INPUT_JSON_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_JSON_BYTES = 2 * 1024 * 1024
MAX_INPUT_NODES = 100_000
MAX_INPUT_DEPTH = 64
MAX_EVIDENCE_ITEMS = 20_000
MAX_PLAN_TASKS = 2_000

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_DRIVE_PATTERN = re.compile(r"[A-Za-z]:")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{index}" for index in range(1, 10)),
        *(f"lpt{index}" for index in range(1, 10)),
    }
)
_HTML_SUFFIXES = frozenset({".htm", ".html"})
_ASSET_SUFFIXES = frozenset(
    {
        ".avif",
        ".bmp",
        ".eot",
        ".gif",
        ".ico",
        ".jpeg",
        ".jpg",
        ".mp3",
        ".mp4",
        ".otf",
        ".png",
        ".svg",
        ".ttf",
        ".wav",
        ".webm",
        ".webp",
        ".woff",
        ".woff2",
    }
)
_SEMANTIC_COMPONENT_TAGS = frozenset({"article", "aside", "footer", "header", "main", "nav"})


class ReconstructionPlanningError(ValueError):
    """The supplied report or proposed blueprint is structurally invalid."""


class ReconstructionPlanningLimitError(ReconstructionPlanningError):
    """A report or plan exceeded a deterministic planning resource bound."""


@dataclass(frozen=True, slots=True)
class ReconstructionPlanResult:
    payload: dict[str, object]
    content_sha256: str
    canonical_payload: bytes
    plan_id: str


def normalize_output_path(path: str) -> str:
    """Return a safe relative POSIX output path or reject it."""
    if not isinstance(path, str) or not path or path != path.strip() or path.endswith("/"):
        raise ReconstructionPlanningError("Output paths must be non-empty normalized strings.")
    if (
        path.startswith(("/", "\\"))
        or "\\" in path
        or _DRIVE_PATTERN.match(path) is not None
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
    ):
        raise ReconstructionPlanningError("Output paths must be safe relative POSIX paths.")

    segments: list[str] = []
    for segment in path.split("/"):
        if segment in {"", "."}:
            continue
        if segment == "..":
            raise ReconstructionPlanningError("Output paths cannot traverse parent directories.")
        if segment.endswith((".", " ")) or ":" in segment:
            raise ReconstructionPlanningError("Output paths contain an unsafe path segment.")
        if segment.split(".", maxsplit=1)[0].casefold() in _WINDOWS_RESERVED_NAMES:
            raise ReconstructionPlanningError("Output paths cannot use reserved device names.")
        segments.append(segment)
    if not segments:
        raise ReconstructionPlanningError("Output paths must identify a file.")
    normalized = "/".join(segments)
    if len(normalized) > 1024:
        raise ReconstructionPlanningLimitError("An output path exceeds the supported path length.")
    return normalized


def _inspect_json_value(value: object, *, label: str) -> int:
    nodes = 0
    estimated_bytes = 0
    active_containers: set[int] = set()

    def visit(item: object, depth: int) -> None:
        nonlocal nodes, estimated_bytes
        nodes += 1
        if nodes > MAX_INPUT_NODES:
            raise ReconstructionPlanningLimitError(f"{label} exceeds the JSON node limit.")
        if depth > MAX_INPUT_DEPTH:
            raise ReconstructionPlanningLimitError(f"{label} exceeds the JSON nesting limit.")
        if item is None or isinstance(item, bool):
            estimated_bytes += 5
        elif isinstance(item, str):
            try:
                estimated_bytes += len(item.encode("utf-8", errors="strict")) + 2
            except UnicodeEncodeError as error:
                raise ReconstructionPlanningError(f"{label} contains invalid Unicode.") from error
        elif isinstance(item, int):
            estimated_bytes += len(str(item))
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise ReconstructionPlanningError(f"{label} contains a non-finite number.")
            estimated_bytes += 24
        elif isinstance(item, dict):
            identity = id(item)
            if identity in active_containers:
                raise ReconstructionPlanningError(f"{label} contains a circular reference.")
            active_containers.add(identity)
            estimated_bytes += 2
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ReconstructionPlanningError(f"{label} contains a non-string object key.")
                visit(key, depth + 1)
                visit(child, depth + 1)
            active_containers.remove(identity)
        elif isinstance(item, list):
            identity = id(item)
            if identity in active_containers:
                raise ReconstructionPlanningError(f"{label} contains a circular reference.")
            active_containers.add(identity)
            estimated_bytes += 2
            for child in item:
                visit(child, depth + 1)
            active_containers.remove(identity)
        else:
            raise ReconstructionPlanningError(f"{label} must contain JSON-compatible values only.")
        if estimated_bytes > MAX_INPUT_JSON_BYTES:
            raise ReconstructionPlanningLimitError(f"{label} exceeds the input size limit.")

    visit(value, 0)
    return estimated_bytes


def _json_copy(value: object, *, label: str) -> object:
    _inspect_json_value(value, label=label)
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8", errors="strict")
        if len(encoded) > MAX_INPUT_JSON_BYTES:
            raise ReconstructionPlanningLimitError(f"{label} exceeds the input size limit.")
        return json.loads(encoded)
    except ReconstructionPlanningError:
        raise
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as error:
        raise ReconstructionPlanningError(f"{label} cannot be copied as canonical JSON.") from error


def _identifier(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ReconstructionPlanningError(f"{label} must be a non-empty identifier.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ReconstructionPlanningError(f"{label} contains control characters.")
    return value


def _sha256(value: object, *, label: str) -> str:
    if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
        raise ReconstructionPlanningError(f"{label} must be a lowercase SHA-256 digest.")
    return value


def _stable_id(prefix: str, identity: Mapping[str, object]) -> str:
    digest = canonical_artifact_sha256(dict(identity))
    return f"{prefix}{digest[:32]}"


def _record_list(payload: Mapping[str, object], key: str) -> list[dict[str, object]]:
    value = payload.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ReconstructionPlanningError(f"Report section {key!r} must be a list of objects.")
    return value


def _string_values(value: object, *, label: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ReconstructionPlanningError(f"{label} must be a list of strings.")
    return value


def _source_reference(section: str, index: int, record: Mapping[str, object]) -> dict[str, object]:
    identity_keys = {
        "entries": ("logical_path", "sha256"),
        "references": ("from_path", "kind", "value", "status"),
        "dependencies": ("manifest_path", "field", "name", "declared_version"),
        "findings": ("path", "code", "reference"),
    }.get(section, ())
    identity = {key: record[key] for key in identity_keys if key in record}
    return {"section": section, "index": index, "identity": identity}


def _evidence_details(
    report: Mapping[str, object],
) -> tuple[list[dict[str, object]], dict[str, dict[str, object]]]:
    behavior = report.get("behavior_ui")
    if not isinstance(behavior, dict):
        raise ReconstructionPlanningError(
            "Planning requires an enriched behavior/UI report section."
        )
    evidence = behavior.get("evidence")
    if not isinstance(evidence, list):
        raise ReconstructionPlanningError("The behavior/UI evidence section must be a list.")
    if len(evidence) > MAX_EVIDENCE_ITEMS:
        raise ReconstructionPlanningLimitError("The report exceeds the planning evidence limit.")

    evidence_by_id: dict[str, dict[str, object]] = {}
    for item in evidence:
        if not isinstance(item, dict):
            raise ReconstructionPlanningError("Behavior/UI evidence entries must be objects.")
        evidence_id = _identifier(item.get("evidence_id"), label="Evidence ID")
        if evidence_id in evidence_by_id:
            raise ReconstructionPlanningError("Behavior/UI evidence IDs must be unique.")
        _identifier(item.get("kind"), label=f"Evidence {evidence_id} kind")
        claim = item.get("claim")
        if not isinstance(claim, str):
            raise ReconstructionPlanningError(f"Evidence {evidence_id} has no valid claim.")
        classification = item.get("classification")
        if classification not in {"source_observed", "inferred", "unknown"}:
            raise ReconstructionPlanningError(
                f"Evidence {evidence_id} has an invalid classification."
            )
        provenance = item.get("provenance")
        if not isinstance(provenance, dict):
            raise ReconstructionPlanningError(f"Evidence {evidence_id} has no provenance object.")
        supports = item.get("supports", [])
        if not isinstance(supports, list) or any(not isinstance(value, str) for value in supports):
            raise ReconstructionPlanningError(
                f"Evidence {evidence_id} has malformed support links."
            )
        if evidence_id in supports or len(supports) != len(set(supports)):
            raise ReconstructionPlanningError(
                f"Evidence {evidence_id} has conflicting support links."
            )
        copied_item = _json_copy(item, label=f"Evidence {evidence_id}")
        if not isinstance(copied_item, dict):
            raise ReconstructionPlanningError(f"Evidence {evidence_id} is malformed.")
        evidence_by_id[evidence_id] = copied_item

    for evidence_id, item in evidence_by_id.items():
        supports = item.get("supports", [])
        if isinstance(supports, list) and any(value not in evidence_by_id for value in supports):
            raise ReconstructionPlanningError(
                f"Evidence {evidence_id} refers to an unknown supporting evidence ID."
            )
    ordered = [evidence_by_id[evidence_id] for evidence_id in sorted(evidence_by_id)]
    return ordered, evidence_by_id


def _path_evidence(evidence: Sequence[Mapping[str, object]]) -> dict[str, list[str]]:
    by_path: dict[str, list[str]] = defaultdict(list)
    for item in evidence:
        evidence_id = item.get("evidence_id")
        provenance = item.get("provenance")
        if isinstance(evidence_id, str) and isinstance(provenance, dict):
            logical_path = provenance.get("logical_path")
            if isinstance(logical_path, str) and logical_path:
                by_path[logical_path.casefold()].append(evidence_id)
    return {path: sorted(set(ids)) for path, ids in by_path.items()}


def _route_for_path(path: str) -> str:
    normalized = normalize_output_path(path)
    without_suffix = (
        normalized.rsplit(".", maxsplit=1)[0]
        if "." in normalized.rsplit("/", 1)[-1]
        else normalized
    )
    if without_suffix == "index":
        return "/"
    if without_suffix.endswith("/index"):
        return f"/{without_suffix[:-6].rstrip('/')}"
    return f"/{without_suffix}"


def _page_name(path: str) -> str:
    stem = path.rsplit("/", maxsplit=1)[-1].rsplit(".", maxsplit=1)[0]
    words = re.findall(r"[A-Za-z0-9]+", stem)
    if not words:
        return "SourcePage"
    return "".join(word[:1].upper() + word[1:] for word in words) + "Page"


def _file_slug(path: str) -> str:
    stem = path.rsplit("/", maxsplit=1)[-1].rsplit(".", maxsplit=1)[0]
    slug = re.sub(r"[^a-z0-9]+", "-", stem.casefold()).strip("-")
    return slug or f"page-{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


def _topological_task_order(tasks: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    by_id: dict[str, Mapping[str, object]] = {}
    dependencies: dict[str, set[str]] = {}
    dependents: dict[str, set[str]] = defaultdict(set)
    for task in tasks:
        task_id = task.get("task_id")
        depends_on = task.get("depends_on", [])
        if not isinstance(task_id, str) or not isinstance(depends_on, list):
            raise ReconstructionPlanningError("Task IDs and dependency lists must be valid.")
        if task_id in by_id:
            raise ReconstructionPlanningError("Task IDs must be unique.")
        if any(not isinstance(value, str) for value in depends_on):
            raise ReconstructionPlanningError(f"Task {task_id} has malformed dependencies.")
        by_id[task_id] = task
        dependencies[task_id] = set(depends_on)
        for dependency in depends_on:
            dependents[dependency].add(task_id)
    if len(tasks) > MAX_PLAN_TASKS:
        raise ReconstructionPlanningLimitError("The plan exceeds the task limit.")
    for task_id, required in dependencies.items():
        if task_id in required or not required.issubset(by_id):
            raise ReconstructionPlanningError(f"Task {task_id} has a dangling or self dependency.")

    ready = sorted(task_id for task_id, required in dependencies.items() if not required)
    ordered_ids: list[str] = []
    while ready:
        task_id = ready.pop(0)
        ordered_ids.append(task_id)
        for dependent in sorted(dependents.get(task_id, set())):
            dependencies[dependent].remove(task_id)
            if (
                not dependencies[dependent]
                and dependent not in ordered_ids
                and dependent not in ready
            ):
                ready.append(dependent)
        ready.sort()
    if len(ordered_ids) != len(by_id):
        raise ReconstructionPlanningError("Task dependencies contain a cycle.")
    return [by_id[task_id] for task_id in ordered_ids]


def _validate_evidence_links(value: object, known_ids: set[str], *, path: str = "plan") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in {"evidence_refs", "supporting_evidence_ids"}:
                if not isinstance(child, list) or any(not isinstance(item, str) for item in child):
                    raise ReconstructionPlanningError(
                        f"{child_path} must be a list of evidence IDs."
                    )
                if any(item not in known_ids for item in child):
                    raise ReconstructionPlanningError(
                        f"{child_path} contains a dangling evidence ID."
                    )
            else:
                _validate_evidence_links(child, known_ids, path=child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _validate_evidence_links(child, known_ids, path=f"{path}[{index}]")


def _unique_record_ids(records: object, *, key: str, label: str) -> set[str]:
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise ReconstructionPlanningError(f"{label} must be a list of objects.")
    identifiers: set[str] = set()
    for record in records:
        identifier = record.get(key)
        if not isinstance(identifier, str) or not identifier or identifier in identifiers:
            raise ReconstructionPlanningError(
                f"{label} identifiers must be unique non-empty strings."
            )
        identifiers.add(identifier)
    return identifiers


def _validate_file_dependency_graph(
    files_by_path: Mapping[str, Mapping[str, object]],
) -> None:
    dependencies: dict[str, set[str]] = {}
    dependents: dict[str, set[str]] = defaultdict(set)
    for path_key, file_item in files_by_path.items():
        raw_dependencies = _string_values(
            file_item.get("depends_on", []), label="File dependencies"
        )
        dependency_keys = [normalize_output_path(path).casefold() for path in raw_dependencies]
        if len(dependency_keys) != len(set(dependency_keys)):
            raise ReconstructionPlanningError("File dependencies cannot contain duplicates.")
        if path_key in dependency_keys or any(key not in files_by_path for key in dependency_keys):
            raise ReconstructionPlanningError(
                "A file dependency is self-referential or unresolved."
            )
        dependencies[path_key] = set(dependency_keys)
        for dependency_key in dependency_keys:
            dependents[dependency_key].add(path_key)

    ready = sorted(path for path, required in dependencies.items() if not required)
    visited: set[str] = set()
    while ready:
        path = ready.pop(0)
        visited.add(path)
        for dependent in sorted(dependents.get(path, set())):
            dependencies[dependent].remove(path)
            if not dependencies[dependent] and dependent not in visited and dependent not in ready:
                ready.append(dependent)
        ready.sort()
    if len(visited) != len(files_by_path):
        raise ReconstructionPlanningError("File dependencies contain a cycle.")


def validate_reconstruction_plan(payload: Mapping[str, object]) -> None:
    """Reject unsafe paths, dangling references, conflicting assignments, and invalid task order."""
    if not isinstance(payload, Mapping):
        raise ReconstructionPlanningError("A reconstruction plan must be an object.")
    _inspect_json_value(dict(payload), label="Plan")
    decisions = payload.get("decisions")
    if not isinstance(decisions, list) or any(not isinstance(item, dict) for item in decisions):
        raise ReconstructionPlanningError("Plan decisions must be a list of objects.")
    evidence_ids: set[str] = set()
    for decision in decisions:
        evidence_id = decision.get("evidence_id")
        if not isinstance(evidence_id, str) or evidence_id in evidence_ids:
            raise ReconstructionPlanningError("Decision evidence IDs must be unique strings.")
        evidence_ids.add(evidence_id)
    _unique_record_ids(decisions, key="decision_id", label="Plan decisions")
    _validate_evidence_links(dict(payload), evidence_ids)

    pages = _record_list(payload, "pages")
    page_ids = _unique_record_ids(pages, key="page_id", label="Plan pages")
    components = _record_list(payload, "components")
    component_ids = _unique_record_ids(components, key="component_id", label="Plan components")
    assets = _record_list(payload, "assets")
    _unique_record_ids(assets, key="mapping_id", label="Asset mappings")
    routes = _record_list(payload, "routes")
    _unique_record_ids(routes, key="mapping_id", label="Route mappings")
    behavior_coverage = _record_list(payload, "behavior_coverage")
    coverage_ids = _unique_record_ids(
        behavior_coverage, key="coverage_id", label="Behavior coverage"
    )

    for page in pages:
        if not isinstance(page, dict):
            raise ReconstructionPlanningError("Plan pages must be objects.")
        parent_page = page.get("parent_page_id")
        if parent_page is not None and (
            not isinstance(parent_page, str) or parent_page not in page_ids
        ):
            raise ReconstructionPlanningError("A page hierarchy reference does not resolve.")
        if any(
            page_id not in page_ids
            for page_id in _string_values(page.get("child_page_ids", []), label="Child page IDs")
        ):
            raise ReconstructionPlanningError("A child page reference does not resolve.")
        if any(
            component_id not in component_ids
            for component_id in _string_values(
                page.get("component_candidate_ids", []), label="Page component references"
            )
        ):
            raise ReconstructionPlanningError(
                "A page component candidate reference does not resolve."
            )
    for component in components:
        if not isinstance(component, dict):
            raise ReconstructionPlanningError("Plan components must be objects.")
        if any(
            page_id not in page_ids
            for page_id in _string_values(
                component.get("candidate_parent_page_ids", []), label="Component page references"
            )
        ):
            raise ReconstructionPlanningError("A component page relationship does not resolve.")

    files = payload.get("files")
    if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
        raise ReconstructionPlanningError("Plan files must be a list of objects.")
    paths_by_key: dict[str, dict[str, object]] = {}
    _unique_record_ids(files, key="file_id", label="Planned files")
    known_paths: set[str] = set()
    for file_item in files:
        output_path = file_item.get("output_path")
        if not isinstance(output_path, str):
            raise ReconstructionPlanningError("Every planned file requires an output path.")
        normalized_path = normalize_output_path(output_path)
        if normalized_path != output_path:
            raise ReconstructionPlanningError("Planned output paths must already be normalized.")
        if file_item.get("requiredness") not in {"required", "optional", "inferred"}:
            raise ReconstructionPlanningError(
                "Planned files must declare required, optional, or inferred status."
            )
        path_key = normalized_path.casefold()
        if path_key in paths_by_key:
            previous = paths_by_key[path_key]
            if previous.get("category") != file_item.get("category"):
                raise ReconstructionPlanningError(
                    "Conflicting assignments target the same output path."
                )
            raise ReconstructionPlanningError("Planned output paths must be unique.")
        known_paths.add(path_key)
        paths_by_key[path_key] = file_item
        source_page_id = file_item.get("source_page_id")
        if source_page_id is not None and (
            not isinstance(source_page_id, str) or source_page_id not in page_ids
        ):
            raise ReconstructionPlanningError("A file page reference does not resolve.")
        source_component_id = file_item.get("source_component_id")
        if source_component_id is not None and (
            not isinstance(source_component_id, str) or source_component_id not in component_ids
        ):
            raise ReconstructionPlanningError("A file component reference does not resolve.")
    _validate_file_dependency_graph(paths_by_key)

    tasks = payload.get("tasks")
    if not isinstance(tasks, list) or any(not isinstance(item, dict) for item in tasks):
        raise ReconstructionPlanningError("Plan tasks must be a list of objects.")
    task_ids = _unique_record_ids(tasks, key="task_id", label="Plan tasks")
    for task in tasks:
        if any(
            normalize_output_path(path).casefold() not in known_paths
            for path in _string_values(task.get("file_paths", []), label="Task file paths")
        ):
            raise ReconstructionPlanningError("A task file reference does not resolve.")
        source_page_id = task.get("source_page_id")
        if source_page_id is not None and (
            not isinstance(source_page_id, str) or source_page_id not in page_ids
        ):
            raise ReconstructionPlanningError("A task page reference does not resolve.")
    for coverage in behavior_coverage:
        if any(
            task_id not in task_ids
            for task_id in _string_values(coverage.get("task_ids", []), label="Coverage task IDs")
        ):
            raise ReconstructionPlanningError(
                "A behavior coverage task reference does not resolve."
            )
    strategy_decisions = payload.get("strategy_decisions")
    if not isinstance(strategy_decisions, dict):
        raise ReconstructionPlanningError("Strategy decisions must be an object.")
    if any(
        coverage_id not in coverage_ids
        for coverage_id in _string_values(
            strategy_decisions.get("preserved_behavior_coverage_refs", []),
            label="Preserved behavior coverage references",
        )
    ):
        raise ReconstructionPlanningError(
            "A strategy behavior coverage reference does not resolve."
        )
    structural_deviations = strategy_decisions.get("structural_deviations", [])
    if not isinstance(structural_deviations, list) or any(
        not isinstance(deviation, dict) for deviation in structural_deviations
    ):
        raise ReconstructionPlanningError("Structural deviations must be a list of objects.")
    for deviation in structural_deviations:
        if any(
            component_id not in component_ids
            for component_id in _string_values(
                deviation.get("component_refs", []), label="Strategy component references"
            )
        ):
            raise ReconstructionPlanningError("A strategy component reference does not resolve.")
        if any(
            coverage_id not in coverage_ids
            for coverage_id in _string_values(
                deviation.get("coverage_refs", []), label="Strategy coverage references"
            )
        ):
            raise ReconstructionPlanningError("A strategy coverage reference does not resolve.")
    ordered = _topological_task_order(tasks)
    if [task.get("task_id") for task in tasks] != [task.get("task_id") for task in ordered]:
        raise ReconstructionPlanningError("Tasks must use the deterministic topological order.")


def _target_configuration(value: Mapping[str, object] | None) -> dict[str, object]:
    selected = TARGET_CONFIGURATION if value is None else value
    copied = _json_copy(dict(selected), label="Target configuration")
    if not isinstance(copied, dict):
        raise ReconstructionPlanningError("Target configuration must be an object.")
    for key, expected in TARGET_CONFIGURATION.items():
        if copied.get(key) != expected:
            raise ReconstructionPlanningError(
                f"Target configuration must use the approved {key} value {expected!r}."
            )
    return copied


def _source_evidence_decisions(
    evidence: Sequence[Mapping[str, object]], *, plan_id: str
) -> list[dict[str, object]]:
    decisions: list[dict[str, object]] = []
    for item in evidence:
        evidence_id = str(item["evidence_id"])
        classification = str(item["classification"])
        decisions.append(
            {
                "decision_id": _stable_id(
                    "decision_", {"plan_id": plan_id, "evidence_id": evidence_id}
                ),
                "evidence_id": evidence_id,
                "status": {
                    "source_observed": "observed_in_source",
                    "inferred": "inferred",
                    "unknown": "unresolved",
                }[classification],
                "classification": classification,
                "claim": item["claim"],
                "kind": item["kind"],
                "evidence_basis": item.get("evidence_basis", ""),
                "confidence": item.get("confidence", "unavailable"),
                "coverage": item.get("coverage", "unavailable"),
                "provenance": item["provenance"],
                "evidence_refs": [evidence_id],
                "supporting_evidence_ids": item.get("supports", []),
                "details": item.get("details", {}),
                "limitation": (
                    "Observed source evidence does not establish runtime behavior."
                    if classification == "source_observed"
                    else None
                ),
            }
        )
    return decisions


def _build_pages(
    entries: Sequence[tuple[int, dict[str, object]]],
    evidence_by_path: Mapping[str, list[str]],
    plan_id: str,
) -> list[dict[str, object]]:
    html_entries = [
        (index, entry)
        for index, entry in entries
        if str(entry.get("logical_path", "")).casefold().endswith(tuple(_HTML_SUFFIXES))
        or entry.get("file_type") == "html"
    ]
    raw: list[tuple[int, dict[str, object], str, str]] = []
    names: dict[str, list[str]] = defaultdict(list)
    for index, entry in html_entries:
        source_path = normalize_output_path(str(entry["logical_path"]))
        page_name = _page_name(source_path)
        raw.append((index, entry, source_path, page_name))
        names[page_name.casefold()].append(source_path)
    pages: list[dict[str, object]] = []
    for index, entry, source_path, page_name in raw:
        if len(names[page_name.casefold()]) > 1:
            page_name = (
                f"{page_name[:-4]}{hashlib.sha256(source_path.encode('utf-8')).hexdigest()[:8]}Page"
            )
        route = _route_for_path(source_path)
        evidence_refs = evidence_by_path.get(source_path.casefold(), [])
        pages.append(
            {
                "page_id": _stable_id("page_", {"plan_id": plan_id, "source_path": source_path}),
                "name": page_name,
                "source_path": source_path,
                "route_candidate": route,
                "status": "inferred",
                "evidence_refs": evidence_refs,
                "report_ref": _source_reference("entries", index, entry),
                "rationale": "HTML page candidate; route reachability remains unverified.",
                "parent_page_id": None,
                "child_page_ids": [],
                "hierarchy_status": "unresolved",
            }
        )
    return pages


def _build_components(
    evidence: Sequence[Mapping[str, object]], pages: Sequence[Mapping[str, object]], plan_id: str
) -> list[dict[str, object]]:
    page_by_path = {
        str(page["source_path"]).casefold(): str(page["page_id"])
        for page in pages
        if isinstance(page.get("source_path"), str) and isinstance(page.get("page_id"), str)
    }
    grouped: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for item in evidence:
        if item.get("kind") != "html_element":
            continue
        details = item.get("details")
        provenance = item.get("provenance")
        if not isinstance(details, dict) or not isinstance(provenance, dict):
            continue
        tag = details.get("tag")
        path = provenance.get("logical_path")
        if (
            isinstance(tag, str)
            and tag.casefold() in _SEMANTIC_COMPONENT_TAGS
            and isinstance(path, str)
        ):
            grouped[tag.casefold()].append(item)

    components: list[dict[str, object]] = []
    for tag in sorted(grouped):
        items = grouped[tag]
        path_values: set[str] = set()
        for item in items:
            provenance = item.get("provenance")
            if isinstance(provenance, dict) and isinstance(provenance.get("logical_path"), str):
                path_values.add(provenance["logical_path"])
        paths = sorted(path_values, key=lambda path: (path.casefold(), path))
        evidence_refs = sorted({str(item["evidence_id"]) for item in items})
        page_ids = sorted(
            {page_by_path[path.casefold()] for path in paths if path.casefold() in page_by_path}
        )
        components.append(
            {
                "component_id": _stable_id("component_", {"plan_id": plan_id, "tag": tag}),
                "name": f"{tag.title()}Region",
                "responsibility": f"Represent source-observed <{tag}> semantic regions.",
                "source_paths": paths,
                "candidate_parent_page_ids": page_ids,
                "relationship_status": "inferred",
                "scope": "shared_candidate" if len(paths) > 1 else "page_candidate",
                "status": "inferred",
                "evidence_refs": evidence_refs,
                "rationale": "Semantic markup suggests a region, not an existing component.",
            }
        )
    return components


def _behavior_kind(item: Mapping[str, object]) -> str:
    kind = str(item.get("kind", "")).casefold()
    if kind in {"form", "form_flow_inference"}:
        return "form"
    if kind == "interactive_control" or "control" in kind:
        return "control"
    if any(part in kind for part in ("event", "handler", "navigation", "route", "interaction")):
        return "interaction"
    if "state" in kind or "state" in str(item.get("claim", "")).casefold():
        return "state_candidate"
    return "source_clue"


def _build_tasks(
    *,
    plan_id: str,
    strategy: str,
    pages: Sequence[Mapping[str, object]],
    evidence: Sequence[Mapping[str, object]],
    files: Sequence[Mapping[str, object]],
    dependencies: Sequence[Mapping[str, object]],
    assets: Sequence[Mapping[str, object]],
    components: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    setup_id = _stable_id("task_", {"plan_id": plan_id, "key": "project-scaffold"})
    shell_id = _stable_id("task_", {"plan_id": plan_id, "key": "application-shell"})
    files_by_path = {str(item["output_path"]): item for item in files}
    tasks: list[dict[str, object]] = [
        {
            "task_id": setup_id,
            "goal": "Establish the approved React, TypeScript, and Vite project structure.",
            "implementation_area": "project_scaffold",
            "depends_on": [],
            "file_paths": sorted(
                (
                    path
                    for path in files_by_path
                    if path in {"package.json", "tsconfig.json", "vite.config.ts", "index.html"}
                ),
                key=lambda value: (value.casefold(), value),
            ),
            "evidence_refs": [],
            "justification": "The target framework and language are explicitly approved inputs.",
            "acceptance_checks": ["Check safe paths and approved target metadata."],
            "risks": ["No package installation or build is performed during planning."],
            "uncertainty": "Tool and dependency versions are not selected by this plan.",
            "strategy_tradeoff": (
                "Keep setup minimal and preserve source-derived structure."
                if strategy == ReconstructionStrategy.FAITHFUL.value
                else "Use conventional modules without unverified libraries."
            ),
            "status": "planned",
        },
        {
            "task_id": shell_id,
            "goal": "Connect the application entry point to an evidence-backed application shell.",
            "implementation_area": "application_shell",
            "depends_on": [setup_id],
            "file_paths": ["src/App.tsx", "src/main.tsx", "src/styles.css"],
            "evidence_refs": [],
            "justification": "The approved target requires a React entry point.",
            "acceptance_checks": ["Review shell boundaries against page and component evidence."],
            "risks": [
                "No source DOM or runtime behavior is reproduced or verified by this planning task."
            ],
            "uncertainty": "Shared layout boundaries await review.",
            "strategy_tradeoff": (
                "Prefer page-local structure and minimal shared abstractions."
                if strategy == ReconstructionStrategy.FAITHFUL.value
                else "Share boundaries only where repeated evidence supports reuse."
            ),
            "status": "planned",
        },
    ]
    shell_task = tasks[1]
    task_for_page: dict[str, str] = {}
    component_task_ids_by_page: dict[str, list[str]] = defaultdict(list)
    component_task_ids: list[str] = []
    for component in components:
        output_path = component.get("proposed_output_path")
        if not isinstance(output_path, str):
            continue
        component_id = str(component["component_id"])
        task_id = _stable_id("task_", {"plan_id": plan_id, "key": f"component:{component_id}"})
        component_task_ids.append(task_id)
        for page_id in _string_values(
            component.get("candidate_parent_page_ids", []), label="Component page references"
        ):
            component_task_ids_by_page[page_id].append(task_id)
        tasks.append(
            {
                "task_id": task_id,
                "goal": f"Review the repeated semantic region candidate in {output_path}.",
                "implementation_area": "shared_component_candidate",
                "depends_on": [setup_id],
                "file_paths": [output_path],
                "evidence_refs": _string_values(
                    component.get("evidence_refs", []), label="Component evidence references"
                ),
                "justification": "This semantic region appears across multiple source pages.",
                "acceptance_checks": [
                    "Confirm repeated regions match before sharing an implementation.",
                    "Retain all page-specific content and behavior requirements.",
                ],
                "risks": [
                    "Repeated markup does not prove identical presentation or runtime behavior."
                ],
                "uncertainty": "Component reuse remains an inferred modernization candidate.",
                "strategy_tradeoff": "Premature reuse may erase page-specific differences.",
                "status": "planned",
            }
        )
    for page in pages:
        source_path = str(page["source_path"])
        page_id = str(page["page_id"])
        task_id = _stable_id("task_", {"plan_id": plan_id, "key": f"page:{source_path}"})
        task_for_page[source_path.casefold()] = task_id
        output_paths = [
            str(item["output_path"])
            for item in files
            if source_path.casefold()
            in {
                value.casefold()
                for value in _string_values(item.get("source_paths", []), label="File source paths")
            }
        ]
        evidence_refs = sorted(
            set(_string_values(page.get("evidence_refs", []), label="Page evidence references"))
        )
        tasks.append(
            {
                "task_id": task_id,
                "goal": f"Plan and implement the page candidate mapped from {source_path}.",
                "implementation_area": "page_candidate",
                "depends_on": [
                    setup_id,
                    *sorted(component_task_ids_by_page.get(page_id, [])),
                ],
                "file_paths": output_paths,
                "evidence_refs": evidence_refs,
                "justification": f"Report lists {source_path}; route is unverified.",
                "acceptance_checks": [
                    "Review page content and cited evidence before implementation.",
                    "Do not claim route or interaction behavior without later tests.",
                ],
                "risks": ["Source HTML does not prove that its route is reachable."],
                "uncertainty": "Page and route boundaries are inferred from HTML files.",
                "strategy_tradeoff": (
                    "Keep this page boundary close to the observed source document."
                    if strategy == ReconstructionStrategy.FAITHFUL.value
                    else "Use a maintainable page module while preserving source clues."
                ),
                "source_page_id": page_id,
                "status": "planned",
            }
        )

    evidence_by_path: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    for item in evidence:
        provenance = item.get("provenance")
        if isinstance(provenance, dict) and isinstance(provenance.get("logical_path"), str):
            evidence_by_path[str(provenance["logical_path"]).casefold()].append(item)
    for source_path in sorted(evidence_by_path):
        candidates = [
            item
            for item in evidence_by_path[source_path]
            if _behavior_kind(item) in {"form", "control", "interaction", "state_candidate"}
        ]
        if not candidates:
            continue
        source_name = next(
            (
                str(provenance["logical_path"])
                for item in candidates
                if isinstance((provenance := item.get("provenance")), dict)
                and isinstance(provenance.get("logical_path"), str)
            ),
            source_path,
        )
        evidence_refs = sorted({str(item["evidence_id"]) for item in candidates})
        task_id = _stable_id("task_", {"plan_id": plan_id, "key": f"behavior-review:{source_path}"})
        dependencies_for_task = (
            [task_for_page[source_path]] if source_path in task_for_page else [setup_id]
        )
        tasks.append(
            {
                "task_id": task_id,
                "goal": f"Review the unconfirmed behavior candidates observed in {source_name}.",
                "implementation_area": "behavior_candidate_review",
                "depends_on": dependencies_for_task,
                "file_paths": [
                    str(item["output_path"])
                    for item in files
                    if source_path.casefold()
                    in {
                        value.casefold()
                        for value in _string_values(
                            item.get("source_paths", []), label="File source paths"
                        )
                    }
                ],
                "evidence_refs": evidence_refs,
                "justification": "These findings are candidates, not user-confirmed requirements.",
                "acceptance_checks": [
                    "Confirm intent with the user or an approved validation stage.",
                    "Do not mark an interaction as working based only on static evidence.",
                ],
                "risks": ["Static event/form clues do not prove working interactions."],
                "uncertainty": "Required behavior and runtime outcomes remain unverified.",
                "strategy_tradeoff": (
                    "Retain the observed interaction shape while documenting unresolved outcomes."
                    if strategy == ReconstructionStrategy.FAITHFUL.value
                    else "Organize behavior modules without changing unconfirmed intent."
                ),
                "status": "planned",
            }
        )

    if assets:
        asset_task = _stable_id("task_", {"plan_id": plan_id, "key": "asset-mapping"})
        tasks.append(
            {
                "task_id": asset_task,
                "goal": "Map source assets to safe public paths and resolve references.",
                "implementation_area": "asset_mapping",
                "depends_on": [setup_id],
                "file_paths": sorted(
                    {str(asset["destination_path"]) for asset in assets},
                    key=lambda value: (value.casefold(), value),
                ),
                "evidence_refs": sorted(
                    {
                        value
                        for asset in assets
                        for value in _string_values(
                            asset.get("evidence_refs", []), label="Asset evidence references"
                        )
                    }
                ),
                "justification": "Inventory paths are known; unresolved references remain.",
                "acceptance_checks": [
                    "Verify each planned asset path and reference before implementation."
                ],
                "risks": ["Planning does not copy, transform, or validate asset contents."],
                "uncertainty": "Asset availability and runtime loading are not tested.",
                "strategy_tradeoff": "Preserve assets; do not propose speculative conversions.",
                "status": "planned",
            }
        )
    if dependencies:
        dependency_task = _stable_id("task_", {"plan_id": plan_id, "key": "dependency-review"})
        tasks.append(
            {
                "task_id": dependency_task,
                "goal": "Review declared packages against the target before adoption.",
                "implementation_area": "dependency_review",
                "depends_on": [setup_id],
                "file_paths": ["package.json"],
                "evidence_refs": [],
                "justification": "Source versions need compatibility review before adoption.",
                "acceptance_checks": ["Review dependency choices without installing packages."],
                "risks": [
                    "Source manifests are untrusted data and do not establish package safety."
                ],
                "uncertainty": "No dependency is installed, resolved, or executed by this plan.",
                "strategy_tradeoff": "Avoid third-party packages without a reviewed requirement.",
                "status": "planned",
            }
        )

    shell_task["depends_on"] = sorted({setup_id, *task_for_page.values(), *component_task_ids})
    ordered = _topological_task_order(tasks)
    return [dict(task) for task in ordered]


def build_reconstruction_plan(
    report_payload: Mapping[str, object],
    *,
    job_id: str,
    source_manifest_sha256: str,
    analysis_report_id: str,
    analysis_report_revision: int,
    analysis_report_sha256: str,
    strategy: ReconstructionStrategy | str,
    target_configuration: Mapping[str, object] | None = None,
    report_payload_schema_version: int = DEFAULT_PAYLOAD_SCHEMA_VERSION,
    report_canonicalization_version: int = DEFAULT_CANONICALIZATION_VERSION,
    planner_version: str = PLANNER_VERSION,
    plan_schema_version: int = PLAN_SCHEMA_VERSION,
) -> ReconstructionPlanResult:
    """Build a canonical plan from one already-verified immutable enriched report."""
    if not isinstance(report_payload, Mapping) or not isinstance(report_payload, dict):
        raise ReconstructionPlanningError("The enriched report payload must be a JSON object.")
    report_copy = _json_copy(report_payload, label="Enriched report")
    if not isinstance(report_copy, dict):
        raise ReconstructionPlanningError("The enriched report payload must be a JSON object.")
    if not isinstance(analysis_report_revision, int) or isinstance(analysis_report_revision, bool):
        raise ReconstructionPlanningError("The enriched report revision must be an integer.")
    if analysis_report_revision <= 1:
        raise ReconstructionPlanningError(
            "Planning requires an enriched report revision after revision 1."
        )
    if (
        not isinstance(report_payload_schema_version, int)
        or isinstance(report_payload_schema_version, bool)
        or report_payload_schema_version <= 0
        or not isinstance(report_canonicalization_version, int)
        or isinstance(report_canonicalization_version, bool)
        or report_canonicalization_version <= 0
    ):
        raise ReconstructionPlanningError("Report artifact versions must be positive integers.")
    if (
        not isinstance(plan_schema_version, int)
        or isinstance(plan_schema_version, bool)
        or plan_schema_version <= 0
    ):
        raise ReconstructionPlanningError("The plan schema version must be a positive integer.")
    planner_version = _identifier(planner_version, label="Planner version")
    job_id = _identifier(job_id, label="Reconstruction job ID")
    analysis_report_id = _identifier(analysis_report_id, label="Analysis report ID")
    source_manifest_sha256 = _sha256(source_manifest_sha256, label="Source manifest hash")
    analysis_report_sha256 = _sha256(analysis_report_sha256, label="Analysis report hash")
    try:
        selected_strategy = ReconstructionStrategy(strategy).value
    except (TypeError, ValueError) as error:
        raise ReconstructionPlanningError(
            "The reconstruction strategy is not supported."
        ) from error
    target = _target_configuration(target_configuration)

    report_manifest = report_copy.get("manifest_sha256")
    behavior = report_copy.get("behavior_ui")
    if report_manifest != source_manifest_sha256:
        raise ReconstructionPlanningError("The report does not match the pinned source manifest.")
    if not isinstance(behavior, dict):
        raise ReconstructionPlanningError(
            "Planning requires an enriched behavior/UI report section."
        )
    behavior_manifest = behavior.get("source_manifest_sha256")
    if behavior_manifest is not None and behavior_manifest != source_manifest_sha256:
        raise ReconstructionPlanningError(
            "Behavior/UI evidence does not match the pinned source manifest."
        )
    actual_report_hash = canonical_artifact_sha256(
        report_copy,
        payload_schema_version=report_payload_schema_version,
        canonicalization_version=report_canonicalization_version,
    )
    if actual_report_hash != analysis_report_sha256:
        raise ReconstructionPlanningError(
            "The enriched report content hash does not match its payload."
        )

    evidence, evidence_by_id = _evidence_details(report_copy)
    evidence_by_path = _path_evidence(evidence)
    raw_entries = _record_list(report_copy, "entries")
    entries: list[tuple[int, dict[str, object]]] = []
    source_path_keys: set[str] = set()
    for index, entry in enumerate(raw_entries):
        logical_path = entry.get("logical_path")
        if not isinstance(logical_path, str):
            raise ReconstructionPlanningError("Every source entry must have a logical path.")
        normalized_source_path = normalize_output_path(logical_path)
        if normalized_source_path != logical_path:
            raise ReconstructionPlanningError("Source entry paths must already be normalized.")
        if normalized_source_path.casefold() in source_path_keys:
            raise ReconstructionPlanningError(
                "Source entry paths must be unique after normalization."
            )
        source_path_keys.add(normalized_source_path.casefold())
        entries.append((index, entry))
    entries.sort(
        key=lambda pair: (str(pair[1]["logical_path"]).casefold(), str(pair[1]["logical_path"]))
    )
    identity = {
        "planner_version": planner_version,
        "plan_schema_version": plan_schema_version,
        "job_id": job_id,
        "source_manifest_sha256": source_manifest_sha256,
        "analysis_report_id": analysis_report_id,
        "analysis_report_revision": analysis_report_revision,
        "analysis_report_sha256": analysis_report_sha256,
        "strategy": selected_strategy,
        "target_configuration": target,
    }
    plan_id = _stable_id("plan_", identity)
    pages = _build_pages(entries, evidence_by_path, plan_id)
    components = _build_components(evidence, pages, plan_id)
    component_ids_by_page: dict[str, list[str]] = defaultdict(list)
    for component in components:
        for page_id in _string_values(
            component.get("candidate_parent_page_ids", []), label="Component page references"
        ):
            component_ids_by_page[page_id].append(str(component["component_id"]))
    for page in pages:
        page["component_candidate_ids"] = sorted(
            component_ids_by_page.get(str(page["page_id"]), [])
        )

    references = _record_list(report_copy, "references")
    dependencies = _record_list(report_copy, "dependencies")
    findings = _record_list(report_copy, "findings")
    source_assets = [
        (index, entry)
        for index, entry in entries
        if str(entry["logical_path"]).rsplit(".", maxsplit=1)[-1].casefold()
        in {suffix.lstrip(".") for suffix in _ASSET_SUFFIXES}
    ]
    assets: list[dict[str, object]] = []
    for index, entry in source_assets:
        source_path = str(entry["logical_path"])
        destination = normalize_output_path(f"public/{source_path}")
        assets.append(
            {
                "mapping_id": _stable_id(
                    "asset_", {"plan_id": plan_id, "source_path": source_path}
                ),
                "source_path": source_path,
                "destination_path": destination,
                "status": "available_in_source_inventory",
                "evidence_refs": evidence_by_path.get(source_path.casefold(), []),
                "report_ref": _source_reference("entries", index, entry),
                "responsibility": "Preserve the inventoried asset path for review.",
            }
        )
    assets.sort(key=lambda item: (str(item["source_path"]).casefold(), str(item["source_path"])))

    navigation: list[dict[str, object]] = []
    unresolved_references: list[dict[str, object]] = []
    for index, reference in enumerate(references):
        status = reference.get("status")
        target_path = reference.get("target_path")
        kind = str(reference.get("kind", ""))
        if status == "resolved" and isinstance(target_path, str):
            if target_path.casefold().endswith(tuple(_HTML_SUFFIXES)):
                navigation.append(
                    {
                        "mapping_id": _stable_id(
                            "navigation_",
                            {"plan_id": plan_id, "index": index, "target_path": target_path},
                        ),
                        "source_path": reference.get("from_path"),
                        "target_path": target_path,
                        "route_candidate": _route_for_path(target_path),
                        "status": "source_reference_resolved_route_unverified",
                        "evidence_refs": evidence_by_path.get(
                            str(reference.get("from_path", "")).casefold(), []
                        ),
                        "report_ref": _source_reference("references", index, reference),
                    }
                )
        else:
            unresolved_references.append(
                {
                    "code": "SOURCE_REFERENCE_UNRESOLVED",
                    "reference_kind": kind,
                    "source_path": reference.get("from_path"),
                    "status": status or "unknown",
                    "report_ref": _source_reference("references", index, reference),
                    "evidence_refs": evidence_by_path.get(
                        str(reference.get("from_path", "")).casefold(), []
                    ),
                }
            )
    navigation.sort(
        key=lambda item: (
            str(item.get("source_path", "")).casefold(),
            str(item.get("target_path", "")).casefold(),
            str(item["mapping_id"]),
        )
    )

    source_dependencies: list[dict[str, object]] = []
    for index, dependency in enumerate(dependencies):
        source_dependencies.append(
            {
                "name": dependency.get("name"),
                "declared_version": dependency.get("declared_version"),
                "manifest_path": dependency.get("manifest_path"),
                "field": dependency.get("field"),
                "status": "declared_in_source_manifest",
                "evidence_refs": [],
                "report_ref": _source_reference("dependencies", index, dependency),
                "decision": "review_before_adoption",
            }
        )
    source_dependencies.sort(
        key=lambda item: (
            str(item.get("name", "")).casefold(),
            str(item.get("manifest_path", "")).casefold(),
            str(item.get("field", "")),
        )
    )

    evidence_decisions = _source_evidence_decisions(evidence, plan_id=plan_id)
    limitation_records: list[dict[str, object]] = []
    source_limitations = report_copy.get("limitations", [])
    if isinstance(source_limitations, list):
        for index, limitation in enumerate(source_limitations):
            limitation_records.append(
                {
                    "code": "SOURCE_ANALYSIS_LIMITATION",
                    "detail": limitation,
                    "report_ref": {"section": "limitations", "index": index},
                    "evidence_refs": [],
                }
            )
    behavior_limitations = behavior.get("limitations", [])
    if isinstance(behavior_limitations, list):
        for index, limitation in enumerate(behavior_limitations):
            if not isinstance(limitation, dict):
                raise ReconstructionPlanningError("Behavior/UI limitations must be objects.")
            limitation_records.append(
                {
                    "code": str(limitation.get("code", "BEHAVIOR_ANALYSIS_LIMITATION")),
                    "detail": limitation,
                    "report_ref": {"section": "behavior_ui.limitations", "index": index},
                    "evidence_refs": evidence_by_path.get(
                        str(limitation.get("path", "")).casefold(), []
                    ),
                }
            )
    limitation_records.extend(unresolved_references)
    if not evidence:
        limitation_records.append(
            {
                "code": "NO_BEHAVIOR_EVIDENCE",
                "detail": "No behavior evidence was available; structure remains unresolved.",
                "report_ref": {"section": "behavior_ui.evidence", "index": None},
                "evidence_refs": [],
            }
        )
    limitation_records.sort(
        key=lambda item: (
            str(item.get("code", "")),
            json.dumps(item.get("detail"), ensure_ascii=False, sort_keys=True, default=str),
            str(item.get("report_ref", {})),
        )
    )

    unknowns: list[dict[str, object]] = [
        {
            "code": "RUNTIME_BEHAVIOR_UNVERIFIED",
            "question": "Do source-visible routes and handlers work at runtime?",
            "status": "unknown",
            "evidence_refs": [],
            "required_user_decision": True,
        },
        {
            "code": "REQUIRED_BEHAVIOR_NOT_USER_CONFIRMED",
            "question": "Which source clues should be treated as required user-visible behavior?",
            "status": "unknown",
            "evidence_refs": [],
            "required_user_decision": True,
        },
    ]
    for decision in evidence_decisions:
        if decision["status"] == "unresolved":
            unknowns.append(
                {
                    "code": "SOURCE_EVIDENCE_UNKNOWN",
                    "question": decision["claim"],
                    "status": "unknown",
                    "evidence_refs": decision["evidence_refs"],
                    "provenance": decision["provenance"],
                }
            )
    for index, finding in enumerate(findings):
        code = finding.get("code")
        if isinstance(code, str) and any(
            marker in code.casefold()
            for marker in ("unsupported", "ambiguous", "missing_construct")
        ):
            unknowns.append(
                {
                    "code": "UNSUPPORTED_OR_AMBIGUOUS_SOURCE_FINDING",
                    "question": finding,
                    "status": "unknown",
                    "evidence_refs": [],
                    "report_ref": _source_reference("findings", index, finding),
                }
            )
    for limitation in limitation_records:
        unknowns.append(
            {
                "code": limitation["code"],
                "question": limitation.get(
                    "detail", limitation.get("reference_kind", "Unresolved source detail.")
                ),
                "status": "unknown",
                "evidence_refs": limitation.get("evidence_refs", []),
                "report_ref": limitation.get("report_ref"),
            }
        )
    if not pages:
        unknowns.append(
            {
                "code": "NO_HTML_PAGE_CANDIDATES",
                "question": "No inventoried HTML document supports page decomposition.",
                "status": "unknown",
                "evidence_refs": [],
                "required_user_decision": True,
            }
        )
    unknowns.sort(key=lambda item: (str(item["code"]), str(item.get("question"))))

    page_files: list[dict[str, object]] = []
    path_counts: dict[str, int] = defaultdict(int)
    for page in pages:
        source_path = str(page["source_path"])
        slug = _file_slug(source_path)
        path_counts[slug.casefold()] += 1
        if path_counts[slug.casefold()] > 1:
            slug = f"{slug}-{hashlib.sha256(source_path.encode('utf-8')).hexdigest()[:8]}"
        page_files.append(
            {
                "file_id": _stable_id("file_", {"plan_id": plan_id, "source_path": source_path}),
                "output_path": normalize_output_path(f"src/pages/{slug}.tsx"),
                "category": "page",
                "responsibility": f"Represent the page candidate from {source_path}.",
                "planned_contents": [
                    "Evidence-linked page structure and source-visible content clues.",
                    "Explicit unresolved route and interaction behavior; no runtime claims.",
                ],
                "depends_on": ["src/styles.css"],
                "evidence_refs": page["evidence_refs"],
                "source_paths": [source_path],
                "source_page_id": page["page_id"],
                "requirement_status": "inferred",
                "requiredness": "inferred",
                "report_ref": page["report_ref"],
            }
        )

    component_files: list[dict[str, object]] = []
    component_paths_by_page: dict[str, list[str]] = defaultdict(list)
    if selected_strategy == ReconstructionStrategy.MODERNIZATION.value:
        for component in components:
            if component.get("scope") != "shared_candidate":
                continue
            component_id = str(component["component_id"])
            name = str(component["name"])
            component_name = name.removesuffix("Region").casefold()
            output_path = normalize_output_path(f"src/components/{component_name}-region.tsx")
            component["proposed_output_path"] = output_path
            for page_id in _string_values(
                component.get("candidate_parent_page_ids", []), label="Component page references"
            ):
                component_paths_by_page[page_id].append(output_path)
            component_files.append(
                {
                    "file_id": _stable_id("file_", {"plan_id": plan_id, "path": output_path}),
                    "output_path": output_path,
                    "category": "shared_component_candidate",
                    "responsibility": f"Model repeated {name} regions if review confirms reuse.",
                    "planned_contents": [
                        "Shared region; preserve page-specific content and behavior."
                    ],
                    "depends_on": ["src/styles.css"],
                    "evidence_refs": component["evidence_refs"],
                    "source_paths": component["source_paths"],
                    "source_component_id": component_id,
                    "requiredness": "inferred",
                    "justification": "The region appears across multiple source page candidates.",
                }
            )
    for page_file in page_files:
        page_id = str(page_file["source_page_id"])
        page_file["depends_on"] = sorted(
            {"src/styles.css", *component_paths_by_page.get(page_id, [])}
        )
    app_dependencies = sorted(
        {
            "src/styles.css",
            *(str(page_file["output_path"]) for page_file in page_files),
            *(str(component_file["output_path"]) for component_file in component_files),
        },
        key=lambda value: (value.casefold(), value),
    )

    files: list[dict[str, object]] = [
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "package.json"}),
            "output_path": "package.json",
            "category": "project_manifest",
            "responsibility": "Declare the approved React, TypeScript, and Vite toolchain.",
            "planned_contents": [
                "Target package metadata and reviewed dependencies; versions remain unspecified."
            ],
            "depends_on": [],
            "evidence_refs": [],
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "Target-required; source package choices remain review-only.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "tsconfig.json"}),
            "output_path": "tsconfig.json",
            "category": "typescript_configuration",
            "responsibility": "Configure TypeScript for the approved React target.",
            "planned_contents": [
                "TypeScript compiler settings selected and reviewed by the future implementation."
            ],
            "depends_on": [],
            "evidence_refs": [],
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "TypeScript is part of the approved target configuration.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "vite.config.ts"}),
            "output_path": "vite.config.ts",
            "category": "build_configuration",
            "responsibility": "Configure the Vite development/build entry for the approved target.",
            "planned_contents": [
                "Minimal Vite configuration; no source project configuration is executed."
            ],
            "depends_on": ["package.json"],
            "evidence_refs": [],
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "Vite is part of the approved target configuration.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "index.html"}),
            "output_path": "index.html",
            "category": "document_entry",
            "responsibility": "Provide the target HTML shell for the React entry point.",
            "planned_contents": ["Root mount element and reference to src/main.tsx."],
            "depends_on": ["src/main.tsx"],
            "evidence_refs": [],
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "Required by the approved Vite application structure.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "src/main.tsx"}),
            "output_path": "src/main.tsx",
            "category": "application_entry",
            "responsibility": "Mount the React application and import global styles.",
            "planned_contents": ["React root entry and application-shell import."],
            "depends_on": ["src/App.tsx", "src/styles.css"],
            "evidence_refs": [],
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "React entry point required by the approved target configuration.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "src/App.tsx"}),
            "output_path": "src/App.tsx",
            "category": "application_shell",
            "responsibility": "Compose evidence-backed pages within a shared application boundary.",
            "planned_contents": [
                "Page composition and navigation decisions pending user confirmation."
            ],
            "depends_on": app_dependencies,
            "evidence_refs": sorted(
                {
                    value
                    for page in pages
                    for value in _string_values(
                        page.get("evidence_refs", []), label="Page evidence references"
                    )
                }
            ),
            "source_paths": [],
            "requirement_status": "inferred",
            "requiredness": "inferred",
            "justification": "Target-required shell; page composition remains inferred.",
        },
        {
            "file_id": _stable_id("file_", {"plan_id": plan_id, "path": "src/styles.css"}),
            "output_path": "src/styles.css",
            "category": "global_styles",
            "responsibility": "Collect target styles and supported source style clues.",
            "planned_contents": [
                "Preserve supported layout clues; responsive behavior remains unverified."
            ],
            "depends_on": [],
            "evidence_refs": sorted(
                {
                    str(item["evidence_id"])
                    for item in evidence
                    if "style" in str(item.get("kind", "")).casefold()
                    or "css" in str(item.get("kind", "")).casefold()
                }
            ),
            "source_paths": [],
            "requirement_status": "required",
            "requiredness": "required",
            "justification": "Target style entry; exact styling remains evidence-driven.",
        },
    ]
    files.extend(page_files)
    files.extend(component_files)
    for asset in assets:
        files.append(
            {
                "file_id": _stable_id(
                    "file_", {"plan_id": plan_id, "path": asset["destination_path"]}
                ),
                "output_path": asset["destination_path"],
                "category": "asset",
                "responsibility": f"Preserve the inventoried asset from {asset['source_path']}.",
                "planned_contents": [
                    "Retain the source asset path; transformation is not proposed."
                ],
                "depends_on": [],
                "evidence_refs": asset["evidence_refs"],
                "source_paths": [asset["source_path"]],
                "requirement_status": "inferred",
                "requiredness": "inferred",
                "report_ref": asset["report_ref"],
            }
        )
    files.sort(key=lambda item: (str(item["output_path"]).casefold(), str(item["output_path"])))
    files = _deduplicate_files(files)

    tasks = _build_tasks(
        plan_id=plan_id,
        strategy=selected_strategy,
        pages=pages,
        evidence=evidence,
        files=files,
        dependencies=source_dependencies,
        assets=assets,
        components=components,
    )
    task_for_evidence: dict[str, list[str]] = defaultdict(list)
    for task in tasks:
        for evidence_id in _string_values(
            task.get("evidence_refs", []), label="Task evidence references"
        ):
            task_for_evidence[evidence_id].append(str(task["task_id"]))
    behavior_coverage: list[dict[str, object]] = []
    for item in evidence:
        if _behavior_kind(item) not in {"form", "control", "interaction", "state_candidate"}:
            continue
        evidence_id = str(item["evidence_id"])
        classification = str(item["classification"])
        linked_tasks = sorted(set(task_for_evidence.get(evidence_id, [])))
        behavior_coverage.append(
            {
                "coverage_id": _stable_id(
                    "coverage_", {"plan_id": plan_id, "evidence_id": evidence_id}
                ),
                "source_clue_status": classification,
                "requirement_status": "not_user_confirmed",
                "coverage_status": "candidate_task_linked" if linked_tasks else "unresolved",
                "evidence_refs": [evidence_id],
                "task_ids": linked_tasks,
                "acceptance_checks": [
                    "Confirm intent and behavior before treating this clue as a requirement."
                ],
                "limitation": "Static clues are not runtime proof or confirmed requirements.",
            }
        )
    behavior_coverage.sort(key=lambda item: str(item["coverage_id"]))
    integration_candidates = [
        {
            "integration_id": _stable_id(
                "integration_", {"plan_id": plan_id, "evidence_id": item["evidence_id"]}
            ),
            "kind": item["kind"],
            "status": item["classification"],
            "claim": item["claim"],
            "evidence_refs": [item["evidence_id"]],
            "provenance": item["provenance"],
            "runtime_status": "unverified",
        }
        for item in evidence
        if any(
            marker in str(item.get("kind", "")).casefold()
            for marker in ("api", "network", "fetch", "xhr", "websocket", "external", "integration")
        )
    ]
    integration_candidates.sort(key=lambda item: str(item["integration_id"]))

    source_classification = report_copy.get("classification", {})
    if not isinstance(source_classification, dict):
        raise ReconstructionPlanningError("The source classification section must be an object.")
    source_summary = {
        "classification": source_classification,
        "inventory_entry_count": len(entries),
        "html_page_candidate_count": len(pages),
        "behavior_evidence_count": len(evidence),
        "source_report_findings": [
            {
                "finding": finding,
                "report_ref": _source_reference("findings", index, finding),
                "evidence_refs": [],
            }
            for index, finding in enumerate(findings)
        ],
    }
    if not evidence:
        source_summary["evidence_status"] = "insufficient"
    else:
        source_summary["evidence_status"] = "bounded_static_evidence"

    target_packages = [
        {"name": "react", "scope": "runtime", "status": "required_by_approved_target"},
        {"name": "react-dom", "scope": "runtime", "status": "required_by_approved_target"},
        {"name": "vite", "scope": "development", "status": "required_by_approved_target"},
        {"name": "typescript", "scope": "development", "status": "required_by_approved_target"},
    ]
    structural_deviations: list[dict[str, object]]
    if selected_strategy == ReconstructionStrategy.FAITHFUL.value:
        style_decision = "Preserve supported styles; avoid speculative redesign."
        architecture_tradeoff = "Preserve source structure over broad refactoring."
        strategy_approach = "Preserve source pages, assets, and clues with minimal changes."
        structural_deviations = [
            {
                "decision": "Map inventoried HTML documents to typed React page modules.",
                "status": "required_target_adaptation",
                "rationale": "React/TypeScript target requires new document structure.",
                "expected_benefit": "Provide target pages while preserving evidence links.",
                "tradeoff": "The target representation is not byte-identical to source HTML.",
                "evidence_refs": sorted(
                    {
                        value
                        for page in pages
                        for value in _string_values(
                            page.get("evidence_refs", []), label="Page evidence references"
                        )
                    }
                ),
                "coverage_refs": sorted(str(item["coverage_id"]) for item in behavior_coverage),
            }
        ]
    else:
        style_decision = "Organize supported styles by page and region; do not claim visual parity."
        architecture_tradeoff = "Share page regions only when repeated evidence supports reuse."
        strategy_approach = "Organize page modules; consider sharing regions only when repeated."
        structural_deviations = [
            {
                "decision": "Use typed page modules as the primary route/content boundary.",
                "status": "inferred_modernization",
                "rationale": "Modules aid review while preserving source page candidates.",
                "expected_benefit": "Separate page roles without unverified routing dependencies.",
                "tradeoff": "Route reachability and page hierarchy remain unverified.",
                "evidence_refs": sorted(
                    {
                        value
                        for page in pages
                        for value in _string_values(
                            page.get("evidence_refs", []), label="Page evidence references"
                        )
                    }
                ),
                "coverage_refs": sorted(str(item["coverage_id"]) for item in behavior_coverage),
            }
        ]
        for component in component_files:
            component_id = str(component["source_component_id"])
            structural_deviations.append(
                {
                    "decision": f"Consider a shared module at {component['output_path']}.",
                    "status": "inferred_modernization_candidate",
                    "rationale": "This semantic region appears on multiple pages.",
                    "expected_benefit": "Reduce duplication if reviews confirm reuse.",
                    "tradeoff": "Premature reuse may erase page-specific behavior.",
                    "evidence_refs": component["evidence_refs"],
                    "component_refs": [component_id],
                    "coverage_refs": sorted(str(item["coverage_id"]) for item in behavior_coverage),
                }
            )
    project_structure = [
        "src/App.tsx",
        "src/main.tsx",
        "src/pages/",
        "src/styles.css",
        "public/",
    ]
    if component_files:
        project_structure.insert(3, "src/components/")

    payload: dict[str, object] = {
        "planner_version": planner_version,
        "plan_schema_version": plan_schema_version,
        "plan_id": plan_id,
        "lineage": {
            **identity,
            "target_configuration": target,
        },
        "architecture": {
            "target": target,
            "entry_point": "src/main.tsx",
            "source_entry_candidates": [
                {
                    "source_path": page["source_path"],
                    "route_candidate": page["route_candidate"],
                    "status": page["status"],
                    "evidence_refs": page["evidence_refs"],
                    "report_ref": page["report_ref"],
                }
                for page in pages
            ],
            "project_structure": project_structure,
            "major_boundaries": [
                {
                    "name": "application_shell",
                    "responsibility": "Compose page candidates and target-wide layout.",
                    "status": "inferred",
                    "evidence_refs": [],
                    "justification": "React target boundary; composition needs review.",
                },
                {
                    "name": "page_modules",
                    "responsibility": "Place each HTML page candidate in its own module.",
                    "status": "inferred",
                    "evidence_refs": sorted(
                        {
                            value
                            for page in pages
                            for value in _string_values(
                                page.get("evidence_refs", []), label="Page evidence references"
                            )
                        }
                    ),
                    "justification": architecture_tradeoff,
                },
            ],
            "shared_infrastructure": [
                {
                    "name": "React application root",
                    "status": "required_by_target",
                    "evidence_refs": [],
                },
                {
                    "name": "Global style entry",
                    "status": "required_target_boundary",
                    "evidence_refs": [],
                },
            ],
            "strategy_tradeoff": architecture_tradeoff,
            "style_responsibility": style_decision,
            "target_package_requirements": target_packages,
            "additional_dependency_recommendations": [],
        },
        "pages": pages,
        "routes": navigation,
        "components": components,
        "strategy_decisions": {
            "selected_strategy": selected_strategy,
            "approach": strategy_approach,
            "structural_deviations": structural_deviations,
            "preserved_behavior_coverage_refs": sorted(
                str(item["coverage_id"]) for item in behavior_coverage
            ),
        },
        "ui_structure": {
            "navigation": navigation,
            "forms": [
                decision
                for decision in evidence_decisions
                if _behavior_kind(evidence_by_id[str(decision["evidence_id"])]) == "form"
            ],
            "interactive_controls": [
                decision
                for decision in evidence_decisions
                if _behavior_kind(evidence_by_id[str(decision["evidence_id"])]) == "control"
            ],
            "responsive_behavior": {
                "status": "unknown",
                "evidence_refs": [],
                "limitation": "No responsive runtime behavior is established by this static plan.",
            },
        },
        "behavior_state": {
            "interaction_candidates": [
                decision
                for decision in evidence_decisions
                if _behavior_kind(evidence_by_id[str(decision["evidence_id"])])
                in {"interaction", "form", "control"}
            ],
            "state_candidates": [
                decision
                for decision in evidence_decisions
                if _behavior_kind(evidence_by_id[str(decision["evidence_id"])]) == "state_candidate"
            ],
            "runtime_behavior_verified": False,
        },
        "assets": assets,
        "integrations": integration_candidates,
        "dependencies": {
            "source_declared": source_dependencies,
            "recommended_additional": [],
            "target_baseline": target_packages,
        },
        "source_summary": source_summary,
        "decisions": evidence_decisions,
        "behavior_coverage": behavior_coverage,
        "files": files,
        "tasks": tasks,
        "limitations": limitation_records,
        "unknowns": unknowns,
        "risks": [
            {
                "code": "STATIC_EVIDENCE_NOT_RUNTIME_PROOF",
                "detail": "Static findings cannot show that generated behavior is correct.",
                "evidence_refs": [],
            },
            {
                "code": "NO_EXECUTION_OR_BUILD_VALIDATION",
                "detail": "Planning does not execute, install, render, build, or browse.",
                "evidence_refs": [],
            },
            {
                "code": "UNCONFIRMED_REQUIREMENTS",
                "detail": "Source clues remain candidates until required behavior is confirmed.",
                "evidence_refs": [],
            },
        ],
        "user_decisions": [
            {
                "decision": "Confirm required routes, content, and interactions.",
                "status": "required_before_generation",
                "evidence_refs": [],
            },
            {
                "decision": "Review inferred boundaries and unresolved asset references.",
                "status": "required_before_generation",
                "evidence_refs": [],
            },
        ],
        "verification": {
            "planning_structure": "validated",
            "source_runtime_checks": "not_performed",
            "build_checks": "not_performed",
            "browser_checks": "not_performed",
        },
    }

    validate_reconstruction_plan(payload)
    try:
        canonical_payload = canonical_artifact_bytes(payload)
    except ValueError as error:
        raise ReconstructionPlanningError("The plan cannot be canonically serialized.") from error
    if len(canonical_payload) > MAX_OUTPUT_JSON_BYTES:
        raise ReconstructionPlanningLimitError("The plan exceeds the output size limit.")
    content_sha256 = canonical_artifact_sha256(payload)
    return ReconstructionPlanResult(
        payload=payload,
        content_sha256=content_sha256,
        canonical_payload=canonical_payload,
        plan_id=plan_id,
    )


def _deduplicate_files(files: Sequence[dict[str, object]]) -> list[dict[str, object]]:
    by_path: dict[str, dict[str, object]] = {}
    for file_item in files:
        output_path = normalize_output_path(str(file_item.get("output_path", "")))
        file_item["output_path"] = output_path
        path_key = output_path.casefold()
        previous = by_path.get(path_key)
        if previous is not None:
            if previous.get("category") != file_item.get("category"):
                raise ReconstructionPlanningError(
                    "Conflicting file assignments target the same output path."
                )
            raise ReconstructionPlanningError("Planned output paths must be unique.")
        by_path[path_key] = file_item

    output_paths = set(by_path)
    for file_item in by_path.values():
        dependencies = file_item.get("depends_on", [])
        if not isinstance(dependencies, list):
            raise ReconstructionPlanningError("File dependencies must be a list.")
        for dependency in dependencies:
            if (
                not isinstance(dependency, str)
                or normalize_output_path(dependency).casefold() not in output_paths
            ):
                raise ReconstructionPlanningError("A planned file dependency does not resolve.")
    return sorted(
        by_path.values(),
        key=lambda item: (str(item["output_path"]).casefold(), str(item["output_path"])),
    )
