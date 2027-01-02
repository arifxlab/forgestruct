"""Deterministic classification, static-reference analysis, and source reporting."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import TypedDict
from urllib.parse import unquote, urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionStage,
)
from backend.app.models.reconstruction import (
    AnalysisReport,
    ReconstructionJob,
    ReconstructionStageCheckpoint,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_inventory import (
    ProjectInventoryError,
    normalize_project_inventory_path,
)
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_behavior_analysis import (
    ReconstructionBehaviorAnalysisError,
    ReconstructionBehaviorAnalysisLimitError,
    build_reconstruction_behavior_evidence,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryError,
    ReconstructionInventoryLimitError,
    ReconstructionInventoryResult,
    coordinate_reconstruction_inventory,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionJobNotFoundError,
    ReconstructionStageTransitionError,
    begin_reconstruction_stage,
    bind_reconstruction_analysis_processing_claim,
    complete_reconstruction_stage,
    fail_reconstruction_stage,
    get_analysis_report_revision,
    persist_analysis_report_only,
    persist_enriched_analysis_report,
)

_ANALYZER_VERSION = "m12.3.1"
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
_FRONTEND_SOURCE_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".ts", ".tsx", ".vue", ".svelte"})
_FRONTEND_CONFIG_NAMES = frozenset(
    {
        "angular.json",
        "next.config.js",
        "next.config.mjs",
        "next.config.ts",
        "nuxt.config.js",
        "nuxt.config.ts",
        "svelte.config.js",
        "tsconfig.json",
        "vite.config.js",
        "vite.config.mjs",
        "vite.config.ts",
        "webpack.config.js",
        "webpack.config.ts",
    }
)
_MANIFEST_NAMES = frozenset({"bower.json", "package.json"})
_DEPENDENCY_FIELDS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
)
_REFERENCE_VALUE_MAX_LENGTH = 512
_DEPENDENCY_NAME_MAX_LENGTH = 256
_DEPENDENCY_VERSION_MAX_LENGTH = 512


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


class _HTMLReferenceParser(HTMLParser):
    def __init__(self, *, max_references: int) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[tuple[str, str]] = []
        self.max_references = max_references
        self.limit_reached = False
        self.in_style = False

    def _add(self, kind: str, value: str) -> None:
        if len(self.references) >= self.max_references:
            self.limit_reached = True
            return
        normalized = value.strip()
        if normalized:
            self.references.append((kind, normalized))

    def _handle_tag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.in_style = tag.casefold() == "style"
        normalized_tag = tag.casefold()
        for raw_name, value in attrs:
            if value is None:
                continue
            name = raw_name.casefold()
            if name in {"src", "poster"}:
                self._add(f"html_{name}", value)
            elif name == "href" and normalized_tag == "link":
                self._add("html_link_href", value)
            elif name in {"href", "xlink:href"} and normalized_tag in {"image", "use"}:
                self._add("html_svg_href", value)
            elif name == "data" and normalized_tag == "object":
                self._add("html_object_data", value)
            elif name == "srcset":
                if value.lstrip().casefold().startswith("data:"):
                    self._add("html_srcset", value)
                else:
                    for candidate in value.split(","):
                        target = candidate.strip().split(maxsplit=1)[0] if candidate.strip() else ""
                        self._add("html_srcset", target)
            elif name == "style":
                css_references, limit_reached = _extract_css_references(
                    value,
                    max_references=self.max_references - len(self.references),
                )
                self.limit_reached = self.limit_reached or limit_reached
                for css_reference in css_references:
                    self._add("html_style_url", css_reference)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_tag(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_tag(tag, attrs)
        self.in_style = False

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "style":
            self.in_style = False

    def handle_data(self, data: str) -> None:
        if self.in_style:
            css_references, limit_reached = _extract_css_references(
                data,
                max_references=self.max_references - len(self.references),
            )
            self.limit_reached = self.limit_reached or limit_reached
            for css_reference in css_references:
                self._add("css_url", css_reference)


class _ClassificationPayload(TypedDict):
    category: str
    signals: list[str]
    limitations: list[str]
    html_paths: list[str]
    manifest_paths: list[str]
    frontend_source_paths: list[str]


def _read_css_string(content: str, index: int) -> tuple[str | None, int]:
    quote = content[index]
    start = index + 1
    index = start
    while index < len(content):
        if content[index] == "\\":
            index += 2
            continue
        if content[index] == quote:
            return content[start:index], index + 1
        index += 1
    return None, len(content)


def _read_css_url(content: str, index: int) -> tuple[str | None, int]:
    index += 3
    while index < len(content) and content[index].isspace():
        index += 1
    if index >= len(content) or content[index] != "(":
        return None, index
    index += 1
    while index < len(content) and content[index].isspace():
        index += 1
    if index < len(content) and content[index] in {"'", '"'}:
        value, index = _read_css_string(content, index)
        if value is None:
            return None, index
        while index < len(content) and content[index].isspace():
            index += 1
        if index < len(content) and content[index] == ")":
            return value.strip(), index + 1
        return None, index
    start = index
    while index < len(content) and content[index] != ")":
        index += 1
    if index >= len(content):
        return None, len(content)
    return content[start:index].strip().strip("'\""), index + 1


def _extract_css_references(
    content: str,
    *,
    max_references: int | None = None,
) -> tuple[list[str], bool]:
    references: list[str] = []

    def add(value: str | None) -> bool:
        if not value:
            return False
        if max_references is not None and len(references) >= max_references:
            return True
        references.append(value.strip())
        return False

    index = 0
    while index < len(content):
        if content.startswith("/*", index):
            comment_end = content.find("*/", index + 2)
            index = len(content) if comment_end < 0 else comment_end + 2
            continue
        if content[index] in {"'", '"'}:
            _, index = _read_css_string(content, index)
            continue
        if content[index : index + 7].casefold() == "@import":
            import_start = index
            index += 7
            while index < len(content) and content[index].isspace():
                index += 1
            if content[index : index + 3].casefold() == "url":
                value, next_index = _read_css_url(content, index)
                index = max(next_index, index + 1)
            elif index < len(content) and content[index] in {"'", '"'}:
                value, next_index = _read_css_string(content, index)
                index = max(next_index, index + 1)
            else:
                value = None
                index = import_start + 7
            if add(value):
                return references, True
            continue
        if content[index : index + 3].casefold() == "url":
            previous = content[index - 1] if index else ""
            if previous.isalnum() or previous in {"_", "-"}:
                index += 1
                continue
            value, next_index = _read_css_url(content, index)
            index = max(next_index, index + 1)
            if add(value):
                return references, True
            continue
        index += 1
    return references, False


def _classification(inventory: ReconstructionInventoryResult) -> _ClassificationPayload:
    entries = inventory.entries
    html_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in _HTML_SUFFIXES
        or entry.file_type == "html"
    ]
    css_or_script_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in {".css", ".js", ".mjs", ".cjs"}
    ]
    asset_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in _ASSET_SUFFIXES
    ]
    frontend_source_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in _FRONTEND_SOURCE_SUFFIXES
    ]
    manifest_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).name.casefold() in _MANIFEST_NAMES
    ]
    config_paths = [
        entry.logical_path
        for entry in entries
        if PurePosixPath(entry.logical_path).name.casefold() in _FRONTEND_CONFIG_NAMES
    ]

    signals: list[str] = []
    if html_paths:
        signals.append("html_entry_or_document")
    if css_or_script_paths:
        signals.append("css_or_javascript_assets")
    if asset_paths:
        signals.append("static_media_or_font_assets")
    if manifest_paths:
        signals.append("recognized_dependency_manifest")
    if config_paths:
        signals.append("recognized_frontend_configuration")
    if frontend_source_paths:
        signals.append("frontend_source_files")

    frontend_markers = bool(manifest_paths or config_paths)
    if frontend_markers and frontend_source_paths:
        category = "frontend_source_project"
        limitations: list[str] = []
    elif len(entries) == 1 and len(html_paths) == 1 and not frontend_markers:
        category = "standalone_html"
        limitations = []
    elif html_paths:
        category = "static_web_project"
        limitations = []
    elif frontend_source_paths or frontend_markers or css_or_script_paths or asset_paths:
        category = "ambiguous"
        limitations = ["No HTML entry point or complete frontend project signal was found."]
    else:
        category = "unsupported"
        limitations = ["No supported web application or frontend project signals were found."]

    return {
        "category": category,
        "signals": sorted(signals),
        "limitations": limitations,
        "html_paths": sorted(html_paths, key=lambda path: (path.casefold(), path)),
        "manifest_paths": sorted(manifest_paths, key=lambda path: (path.casefold(), path)),
        "frontend_source_paths": sorted(
            frontend_source_paths, key=lambda path: (path.casefold(), path)
        ),
    }


def _safe_reference_target(
    document_path: str,
    source_root: str,
    value: str,
) -> tuple[str, str | None]:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "unsafe", None
    if parsed.scheme or value.lstrip().startswith("//"):
        return "external", None
    if not parsed.path:
        return "fragment_or_query", None

    path = unicodedata.normalize("NFC", unquote(parsed.path))
    root_parts = list(PurePosixPath(source_root).parts) if source_root else []
    parts = (
        root_parts.copy()
        if path.startswith("/")
        else list(PurePosixPath(document_path).parent.parts)
    )
    for segment in path.split("/"):
        if segment in {"", "."}:
            continue
        if segment == "..":
            if len(parts) <= len(root_parts):
                return "unsafe", None
            parts.pop()
        else:
            parts.append(segment)
    if not parts:
        return "local", ""
    try:
        return "local", normalize_project_inventory_path("/".join(parts), max_depth=64)
    except ProjectInventoryError:
        return "unsafe", None


def _safe_reference_display(value: str) -> tuple[str, bool]:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "[invalid reference omitted]", True
    scheme = parsed.scheme.casefold()
    if scheme in {"blob", "data", "javascript"}:
        return f"[{scheme} reference omitted]", True
    if scheme == "file":
        return "[file reference omitted]", True

    redacted = bool(parsed.query or parsed.fragment)
    netloc = parsed.netloc
    if "@" in netloc:
        host = parsed.hostname or ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
        redacted = True
    display = urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    return display, redacted


def _safe_dependency_version(value: str) -> tuple[str, bool]:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "[invalid declaration omitted]", True
    if not parsed.scheme or "://" not in value:
        return value, False
    _, redacted = _safe_reference_display(value)
    display = urlunsplit((parsed.scheme, parsed.netloc.split("@")[-1], parsed.path, "", ""))
    if "@" in parsed.netloc:
        host = parsed.hostname or ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
        display = urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    return display, redacted


def _reference_record(
    *,
    source_path: str,
    document_path: str,
    source_root: str,
    kind: str,
    value: str,
    known_paths: set[str],
    known_directories: set[str],
) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    status, target = _safe_reference_target(document_path, source_root, value)
    if status == "fragment_or_query":
        return None, None
    display_value, value_redacted = _safe_reference_display(value)
    reference: dict[str, object] = {
        "source_path": source_path,
        "from_path": document_path,
        "kind": kind,
        "value": display_value[:_REFERENCE_VALUE_MAX_LENGTH],
        "status": status,
    }
    if value_redacted:
        reference["value_redacted"] = True
    if len(display_value) > _REFERENCE_VALUE_MAX_LENGTH:
        reference["value_truncated"] = True
    if status == "local" and target is not None:
        reference["target_path"] = target
        target_key = target.casefold()
        if target_key in known_paths:
            reference["status"] = "resolved"
            return reference, None
        if target == "" and any(
            index_file.casefold() in known_paths for index_file in ("index.html", "index.htm")
        ):
            reference["status"] = "resolved"
            return reference, None
        if target_key in known_directories and any(
            f"{target}/{index_file}".casefold() in known_paths
            for index_file in ("index.html", "index.htm")
        ):
            reference["status"] = "resolved"
            return reference, None
        reference["status"] = "unresolved"
        return reference, {
            "code": "LOCAL_REFERENCE_UNRESOLVED",
            "source_path": source_path,
            "path": document_path,
            "reference": display_value[:_REFERENCE_VALUE_MAX_LENGTH],
        }
    if status == "unsafe":
        return reference, {
            "code": "LOCAL_REFERENCE_UNSAFE_PATH",
            "source_path": source_path,
            "path": document_path,
            "reference": display_value[:_REFERENCE_VALUE_MAX_LENGTH],
        }
    return reference, None


def _analyze_references(
    inventory: ReconstructionInventoryResult,
    *,
    max_references: int,
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[str]]:
    known_paths = {entry.logical_path.casefold() for entry in inventory.entries}
    known_directories = {
        "/".join(entry.logical_path.split("/")[:index]).casefold()
        for entry in inventory.entries
        for index in range(1, len(entry.logical_path.split("/")))
    }
    references: list[dict[str, object]] = []
    findings: list[dict[str, object]] = []
    limitations: list[str] = []
    for text_file in inventory.text_files:
        if text_file.limitation is not None:
            code = "PARSER_INPUT_LIMIT"
            findings.append(
                {
                    "code": code,
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                    "limit": text_file.limitation,
                }
            )
            limitations.append(f"Parser input was omitted for {text_file.logical_path}.")
            continue
        if text_file.content is None:
            continue
        try:
            content = text_file.content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            findings.append(
                {
                    "code": "PARSER_ENCODING_UNSUPPORTED",
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                }
            )
            limitations.append(f"Text encoding was unsupported for {text_file.logical_path}.")
            continue

        suffix = PurePosixPath(text_file.logical_path).suffix.casefold()
        raw_references: list[tuple[str, str]]
        reference_limit_reached = False
        if suffix in _HTML_SUFFIXES:
            parser = _HTMLReferenceParser(max_references=max_references - len(references))
            parser.feed(content)
            parser.close()
            raw_references = parser.references
            reference_limit_reached = parser.limit_reached
        elif suffix == ".css":
            found_references, reference_limit_reached = _extract_css_references(
                content,
                max_references=max_references - len(references),
            )
            raw_references = [("css_url", value) for value in found_references]
        else:
            continue

        for kind, value in raw_references:
            reference, finding = _reference_record(
                source_path=text_file.source_path,
                document_path=text_file.logical_path,
                source_root=text_file.source_root,
                kind=kind,
                value=value,
                known_paths=known_paths,
                known_directories=known_directories,
            )
            if reference is not None:
                references.append(reference)
            if finding is not None:
                findings.append(finding)
        if reference_limit_reached:
            limitations.append("Static reference count limit was reached.")
            findings.append({"code": "STATIC_REFERENCE_COUNT_LIMIT"})
            break

    references.sort(
        key=lambda item: (
            str(item["source_path"]).casefold(),
            str(item["from_path"]).casefold(),
            str(item["kind"]),
            str(item["value"]),
            str(item["status"]),
        )
    )
    return references, findings, sorted(set(limitations))


def _analyze_manifests(
    inventory: ReconstructionInventoryResult,
    *,
    max_dependencies: int,
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[str]]:
    manifest_paths = {
        entry.logical_path.casefold()
        for entry in inventory.entries
        if PurePosixPath(entry.logical_path).name.casefold() in _MANIFEST_NAMES
    }
    declarations: list[dict[str, object]] = []
    findings: list[dict[str, object]] = []
    limitations: list[str] = []
    dependency_limit_reached = False
    processed_dependency_count = 0
    for text_file in inventory.text_files:
        if text_file.logical_path.casefold() not in manifest_paths:
            continue
        if text_file.limitation is not None:
            findings.append(
                {
                    "code": "DEPENDENCY_MANIFEST_INPUT_LIMIT",
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                    "limit": text_file.limitation,
                }
            )
            limitations.append(f"Dependency manifest was not inspected: {text_file.logical_path}.")
            continue
        if text_file.content is None:
            findings.append(
                {
                    "code": "DEPENDENCY_MANIFEST_CONTENT_MISSING",
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                }
            )
            continue
        try:
            manifest = json.loads(
                text_file.content.decode("utf-8-sig", errors="strict"),
                object_pairs_hook=_unique_json_object,
            )
        except (UnicodeDecodeError, ValueError, RecursionError):
            findings.append(
                {
                    "code": "DEPENDENCY_MANIFEST_MALFORMED",
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                }
            )
            limitations.append(f"Dependency manifest was malformed: {text_file.logical_path}.")
            continue
        if not isinstance(manifest, dict):
            findings.append(
                {
                    "code": "DEPENDENCY_MANIFEST_ROOT_INVALID",
                    "source_path": text_file.source_path,
                    "path": text_file.logical_path,
                }
            )
            continue
        for field in _DEPENDENCY_FIELDS:
            dependencies = manifest.get(field, {})
            if not isinstance(dependencies, dict):
                findings.append(
                    {
                        "code": "DEPENDENCY_FIELD_INVALID",
                        "source_path": text_file.source_path,
                        "path": text_file.logical_path,
                        "field": field,
                    }
                )
                continue
            for name, declared_version in dependencies.items():
                if processed_dependency_count >= max_dependencies:
                    dependency_limit_reached = True
                    break
                processed_dependency_count += 1
                if (
                    not isinstance(name, str)
                    or not name
                    or len(name) > _DEPENDENCY_NAME_MAX_LENGTH
                    or not isinstance(declared_version, str)
                    or not declared_version
                    or len(declared_version) > _DEPENDENCY_VERSION_MAX_LENGTH
                ):
                    findings.append(
                        {
                            "code": "DEPENDENCY_DECLARATION_INVALID",
                            "source_path": text_file.source_path,
                            "path": text_file.logical_path,
                            "field": field,
                        }
                    )
                    continue
                try:
                    name.encode("utf-8", errors="strict")
                    declared_version.encode("utf-8", errors="strict")
                except UnicodeEncodeError:
                    findings.append(
                        {
                            "code": "DEPENDENCY_DECLARATION_INVALID",
                            "source_path": text_file.source_path,
                            "path": text_file.logical_path,
                            "field": field,
                        }
                    )
                    continue
                safe_version, version_redacted = _safe_dependency_version(declared_version)
                declarations.append(
                    {
                        "source_path": text_file.source_path,
                        "manifest_path": text_file.logical_path,
                        "field": field,
                        "name": name,
                        "declared_version": safe_version,
                        "value_redacted": version_redacted,
                    }
                )
            if dependency_limit_reached:
                break
        if dependency_limit_reached:
            findings.append({"code": "DEPENDENCY_DECLARATION_LIMIT"})
            limitations.append("Dependency declaration count limit was reached.")
            break

    declarations.sort(
        key=lambda item: (
            str(item["manifest_path"]).casefold(),
            str(item["field"]),
            str(item["name"]).casefold(),
            str(item["name"]),
        )
    )
    return declarations, findings, sorted(set(limitations))


def build_reconstruction_source_report(
    inventory: ReconstructionInventoryResult,
    *,
    max_references: int = 5000,
    max_dependencies: int = 5000,
) -> dict[str, object]:
    """Build the versioned deterministic report payload without persisting it."""

    classification = _classification(inventory)
    references, reference_findings, reference_limitations = _analyze_references(
        inventory, max_references=max_references
    )
    dependencies, dependency_findings, dependency_limitations = _analyze_manifests(
        inventory, max_dependencies=max_dependencies
    )
    findings = reference_findings + dependency_findings
    category = classification["category"]
    if category == "ambiguous":
        findings.append({"code": "SOURCE_CLASSIFICATION_AMBIGUOUS"})
    elif category == "unsupported":
        findings.append({"code": "SOURCE_CLASSIFICATION_UNSUPPORTED"})

    findings.sort(
        key=lambda item: (
            str(item.get("source_path", "")).casefold(),
            str(item.get("path", "")).casefold(),
            str(item["code"]),
            str(item.get("reference", "")),
        )
    )
    limitations = sorted(
        set(list(classification["limitations"]) + reference_limitations + dependency_limitations)
    )
    payload: dict[str, object] = {
        "schema_version": 1,
        "analyzer_version": _ANALYZER_VERSION,
        "manifest_sha256": inventory.manifest_sha256,
        "classification": classification,
        "sources": [
            {
                "file_asset_id": str(source.file_asset_id),
                "source_path": source.source_path,
                "role": source.role,
                "source_filename": source.source_filename,
                "size_bytes": source.source_size_bytes,
                "sha256": source.source_sha256,
                "source_format": source.source_format,
                "inventory_sha256": source.inventory_sha256,
                "file_count": source.file_count,
                "total_bytes": source.total_bytes,
            }
            for source in inventory.sources
        ],
        "entries": [
            {
                "file_asset_id": str(entry.file_asset_id),
                "source_path": entry.source_path,
                "role": entry.role,
                "source_entry_path": entry.source_entry_path,
                "logical_path": entry.logical_path,
                "size_bytes": entry.size_bytes,
                "sha256": entry.sha256,
                "file_type": entry.file_type,
            }
            for entry in inventory.entries
        ],
        "references": references,
        "dependencies": dependencies,
        "limitations": limitations,
        "findings": findings,
    }
    canonical_payload = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload["report_sha256"] = hashlib.sha256(canonical_payload).hexdigest()
    return payload


def canonical_report_sha256(payload: dict[str, object]) -> str:
    """Return the canonical report hash, excluding its own hash field."""

    content = {key: value for key, value in payload.items() if key != "report_sha256"}
    canonical = json.dumps(content, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _AnalysisProgress:
    status: ReconstructionJobStatus
    current_stage: ReconstructionStage | None
    manifest_sha256: str
    analysis_report_id: UUID | None
    reconstruction_plan_id: UUID | None
    checkpoints: dict[ReconstructionStage, ReconstructionStageCheckpoint]
    report: AnalysisReport | None
    latest_report: AnalysisReport | None


async def _load_analysis_progress(
    session: AsyncSession,
    reconstruction_job_id: UUID,
) -> _AnalysisProgress:
    if session.in_transaction():
        raise RuntimeError("Reconstruction analysis requires an inactive session transaction.")
    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob).where(ReconstructionJob.id == reconstruction_job_id)
        )
        if job is None:
            raise ReconstructionJobNotFoundError("Reconstruction job not found.")
        checkpoints = (
            await session.scalars(
                select(ReconstructionStageCheckpoint).where(
                    ReconstructionStageCheckpoint.reconstruction_job_id == reconstruction_job_id
                )
            )
        ).all()
        report = await session.scalar(
            select(AnalysisReport).where(
                AnalysisReport.reconstruction_job_id == reconstruction_job_id,
                AnalysisReport.revision == 1,
            )
        )
        latest_report = await session.scalar(
            select(AnalysisReport).where(
                AnalysisReport.reconstruction_job_id == reconstruction_job_id,
                AnalysisReport.id == job.analysis_report_id,
            )
        )
        progress = _AnalysisProgress(
            status=job.status,
            current_stage=job.current_stage,
            manifest_sha256=job.manifest_sha256,
            analysis_report_id=job.analysis_report_id,
            reconstruction_plan_id=job.reconstruction_plan_id,
            checkpoints={checkpoint.stage: checkpoint for checkpoint in checkpoints},
            report=report,
            latest_report=latest_report,
        )
    return progress


async def _prepare_stage(
    session: AsyncSession,
    reconstruction_job_id: UUID,
    stage: ReconstructionStage,
) -> ReconstructionStageCheckpoint | None:
    progress = await _load_analysis_progress(session, reconstruction_job_id)
    if progress.status != ReconstructionJobStatus.RUNNING:
        raise ReconstructionStageTransitionError("Source analysis requires a running job.")
    if progress.reconstruction_plan_id is not None:
        raise ReconstructionStageTransitionError("M12.3 cannot replace an existing plan.")

    checkpoint = progress.checkpoints.get(stage)
    if checkpoint is not None and checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED:
        return None
    if checkpoint is not None and checkpoint.status == ReconstructionCheckpointStatus.RUNNING:
        if progress.current_stage != stage or checkpoint.recovery_count == 0:
            raise ReconstructionStageTransitionError(
                "A running stage can resume only after explicit job recovery."
            )
        return checkpoint
    return await begin_reconstruction_stage(
        session,
        job_id=reconstruction_job_id,
        stage=stage,
    )


def _validate_report(progress: _AnalysisProgress) -> AnalysisReport:
    report = progress.report
    if (
        report is None
        or report.source_manifest_sha256 != progress.manifest_sha256
        or progress.reconstruction_plan_id is not None
    ):
        raise ReconstructionInventoryError(
            "The persisted source report is inconsistent with the active job manifest."
        )
    report_hash = report.payload.get("report_sha256")
    if not isinstance(report_hash, str) or report_hash != canonical_report_sha256(report.payload):
        raise ReconstructionInventoryError("The persisted source report hash is invalid.")
    if report.content_sha256 != canonical_artifact_sha256(
        report.payload,
        payload_schema_version=report.payload_schema_version,
        canonicalization_version=report.canonicalization_version,
    ):
        raise ReconstructionInventoryError("The persisted source artifact hash is invalid.")
    if progress.analysis_report_id == report.id:
        return report
    latest_report = progress.latest_report
    behavior_checkpoint = progress.checkpoints.get(ReconstructionStage.BEHAVIOR_UI_ANALYSIS)
    if (
        latest_report is None
        or latest_report.revision <= 1
        or latest_report.parent_report_id != report.id
        or latest_report.parent_report_sha256 != report.content_sha256
        or latest_report.source_manifest_sha256 != progress.manifest_sha256
        or behavior_checkpoint is None
        or behavior_checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
        or latest_report.content_sha256
        != canonical_artifact_sha256(
            latest_report.payload,
            payload_schema_version=latest_report.payload_schema_version,
            canonicalization_version=latest_report.canonicalization_version,
        )
    ):
        raise ReconstructionInventoryError(
            "The latest enriched report is inconsistent with its immutable source parent."
        )
    return report


async def _record_stage_failure(
    session: AsyncSession,
    *,
    reconstruction_job_id: UUID,
    stage: ReconstructionStage,
    attempt_number: int,
    error: Exception,
) -> None:
    if isinstance(error, ReconstructionBehaviorAnalysisLimitError):
        error_code = "BEHAVIOR_UI_ANALYSIS_LIMIT"
        message = "Behavior/UI analysis exceeded its configured processing limit."
    elif isinstance(error, ReconstructionBehaviorAnalysisError):
        error_code = "BEHAVIOR_UI_ANALYSIS_FAILED"
        message = "Deterministic behavior/UI analysis could not complete its consistency checks."
    elif stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS and isinstance(
        error, ReconstructionInventoryLimitError
    ):
        error_code = f"BEHAVIOR_UI_INVENTORY_LIMIT_{error.limit.upper()}"
        message = "Behavior/UI source capture exceeded a configured inventory limit."
    elif stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS and isinstance(
        error, ReconstructionInventoryError
    ):
        error_code = "BEHAVIOR_UI_INVENTORY_FAILED"
        message = "Behavior/UI source inventory did not pass its integrity checks."
    elif isinstance(error, ReconstructionInventoryLimitError):
        error_code = f"SOURCE_INVENTORY_LIMIT_{error.limit.upper()}"
        message = "Source inventory exceeded a configured aggregate limit."
    elif isinstance(error, ReconstructionInventoryError):
        error_code = "SOURCE_INVENTORY_FAILED"
        message = "Deterministic source inventory did not pass its integrity checks."
    elif stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS:
        error_code = "BEHAVIOR_UI_ANALYSIS_FAILED"
        message = "Deterministic behavior/UI analysis could not complete."
    else:
        error_code = "SOURCE_ANALYSIS_FAILED"
        message = "Deterministic source analysis could not complete."
    try:
        await fail_reconstruction_stage(
            session,
            job_id=reconstruction_job_id,
            stage=stage,
            attempt_number=attempt_number,
            error_code=error_code,
            error=message,
        )
    except ReconstructionStageTransitionError:
        # A newer recovery attempt owns the checkpoint; the stale attempt must not overwrite it.
        return


async def analyze_reconstruction_sources(
    session: AsyncSession,
    reconstruction_job_id: UUID,
    settings: Settings | None = None,
    processing_claim: ProcessingClaim | None = None,
) -> AnalysisReport:
    """Run ordered M12.3 checkpoints and persist report-only source evidence."""

    effective_settings = settings or get_settings()
    progress = await _load_analysis_progress(session, reconstruction_job_id)
    if progress.status != ReconstructionJobStatus.RUNNING:
        raise ReconstructionStageTransitionError("Source analysis requires a running job.")

    inventory: ReconstructionInventoryResult | None = None
    classification_checkpoint = await _prepare_stage(
        session,
        reconstruction_job_id,
        ReconstructionStage.CLASSIFICATION,
    )
    if classification_checkpoint is not None and processing_claim is not None:
        classification_checkpoint = await bind_reconstruction_analysis_processing_claim(
            session,
            job_id=reconstruction_job_id,
            stage=ReconstructionStage.CLASSIFICATION,
            claim=processing_claim,
        )
    if classification_checkpoint is not None:
        try:
            inventory = await coordinate_reconstruction_inventory(
                session, reconstruction_job_id, effective_settings
            )
            await complete_reconstruction_stage(
                session,
                job_id=reconstruction_job_id,
                stage=ReconstructionStage.CLASSIFICATION,
                attempt_number=classification_checkpoint.attempt_count,
                checkpoint_data={
                    "manifest_sha256": inventory.manifest_sha256,
                    "source_count": len(inventory.sources),
                    "entry_count": inventory.file_count,
                    "total_input_bytes": inventory.total_input_bytes,
                    "total_expanded_bytes": inventory.total_expanded_bytes,
                },
            )
        except Exception as error:
            await _record_stage_failure(
                session,
                reconstruction_job_id=reconstruction_job_id,
                stage=ReconstructionStage.CLASSIFICATION,
                attempt_number=classification_checkpoint.attempt_count,
                error=error,
            )
            raise

    asset_checkpoint = await _prepare_stage(
        session,
        reconstruction_job_id,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    )
    if asset_checkpoint is None:
        return _validate_report(await _load_analysis_progress(session, reconstruction_job_id))
    if processing_claim is not None:
        asset_checkpoint = await bind_reconstruction_analysis_processing_claim(
            session,
            job_id=reconstruction_job_id,
            stage=ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
            claim=processing_claim,
        )

    try:
        progress = await _load_analysis_progress(session, reconstruction_job_id)
        if progress.report is not None:
            report = _validate_report(progress)
        else:
            if inventory is None:
                inventory = await coordinate_reconstruction_inventory(
                    session, reconstruction_job_id, effective_settings
                )
            report_payload = build_reconstruction_source_report(
                inventory,
                max_references=effective_settings.reconstruction_inventory_max_references,
                max_dependencies=(
                    effective_settings.reconstruction_inventory_max_dependency_declarations
                ),
            )
            report = await persist_analysis_report_only(
                session,
                job_id=reconstruction_job_id,
                report_payload=report_payload,
                stage=ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
                attempt_number=asset_checkpoint.attempt_count,
            )
        await complete_reconstruction_stage(
            session,
            job_id=reconstruction_job_id,
            stage=ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
            attempt_number=asset_checkpoint.attempt_count,
            checkpoint_data={
                "report_revision": report.revision,
                "report_sha256": report.payload["report_sha256"],
            },
        )
        return report
    except Exception as error:
        await _record_stage_failure(
            session,
            reconstruction_job_id=reconstruction_job_id,
            stage=ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
            attempt_number=asset_checkpoint.attempt_count,
            error=error,
        )
        raise


def _validate_enriched_report(progress: _AnalysisProgress) -> AnalysisReport:
    source_report = _validate_report(progress)
    report = progress.latest_report
    checkpoint = progress.checkpoints.get(ReconstructionStage.BEHAVIOR_UI_ANALYSIS)
    if (
        report is None
        or report.id == source_report.id
        or report.parent_report_id != source_report.id
        or report.parent_report_sha256 != source_report.content_sha256
        or report.source_manifest_sha256 != progress.manifest_sha256
        or checkpoint is None
        or checkpoint.status != ReconstructionCheckpointStatus.SUCCEEDED
        or "behavior_ui" not in report.payload
    ):
        raise ReconstructionBehaviorAnalysisError(
            "The behavior/UI checkpoint has no valid enriched report snapshot."
        )
    return report


async def analyze_reconstruction_behavior_ui(
    session: AsyncSession,
    reconstruction_job_id: UUID,
    settings: Settings | None = None,
    processing_claim: ProcessingClaim | None = None,
) -> AnalysisReport:
    """Append deterministic behavior/UI evidence as an independent report revision."""

    effective_settings = settings or get_settings()
    checkpoint = await _prepare_stage(
        session,
        reconstruction_job_id,
        ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    if checkpoint is None:
        progress = await _load_analysis_progress(session, reconstruction_job_id)
        report = _validate_enriched_report(progress)
        return await get_analysis_report_revision(
            session,
            job_id=reconstruction_job_id,
            report_id=report.id,
            content_sha256=report.content_sha256,
        )
    if processing_claim is not None:
        checkpoint = await bind_reconstruction_analysis_processing_claim(
            session,
            job_id=reconstruction_job_id,
            stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            claim=processing_claim,
        )

    attempt_number = checkpoint.attempt_count
    try:
        progress = await _load_analysis_progress(session, reconstruction_job_id)
        source_report = _validate_report(progress)
        if progress.latest_report is None or progress.latest_report.id != source_report.id:
            raise ReconstructionBehaviorAnalysisError(
                "Behavior/UI analysis must consume the pinned M12.3 source report."
            )
        inventory = await coordinate_reconstruction_inventory(
            session,
            reconstruction_job_id,
            effective_settings,
            include_frontend_source_text=True,
        )
        if inventory.manifest_sha256 != source_report.source_manifest_sha256:
            raise ReconstructionBehaviorAnalysisError(
                "Behavior/UI inventory does not match the source report manifest."
            )
        report_payload = build_reconstruction_behavior_evidence(
            inventory,
            source_report.payload,
            max_evidence=effective_settings.reconstruction_inventory_max_references,
            timeout_seconds=effective_settings.reconstruction_inventory_timeout_seconds,
        )
        return await persist_enriched_analysis_report(
            session,
            job_id=reconstruction_job_id,
            parent_report_id=source_report.id,
            parent_report_sha256=source_report.content_sha256,
            report_payload=report_payload,
            attempt_number=attempt_number,
        )
    except Exception as error:
        await _record_stage_failure(
            session,
            reconstruction_job_id=reconstruction_job_id,
            stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            attempt_number=attempt_number,
            error=error,
        )
        raise
