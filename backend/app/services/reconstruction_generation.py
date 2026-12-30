"""Deterministic source-preserving React project generation."""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import re
import stat
import sys
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_planning import (
    ReconstructionPlanningError,
    normalize_output_path,
)

if TYPE_CHECKING:
    from backend.app.services.reconstruction_inventory import ReconstructionInventoryResult

GENERATOR_VERSION = "m12.6.2"
MANIFEST_PATH = ".forgestruct/manifest.json"
MAX_SOURCE_FILES = 10_000
MAX_SOURCE_FILE_BYTES = 32 * 1024 * 1024
MAX_SOURCE_TOTAL_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = MAX_SOURCE_FILES + 64

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_CSS_REFERENCE_PATTERN = re.compile(r"url\(\s*['\"]?([^'\")]+)", re.IGNORECASE)
_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|refresh[_-]?token|password)"
    r"\b\s*[:=]\s*['\"]?([A-Za-z0-9._~+/=-]{16,})"
)
_SECRET_TOKEN_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{24,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)
_TRANSIENT_DIRECTORY_NAMES = frozenset(
    {".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "__pycache__", "node_modules"}
)
_TRANSIENT_SUFFIXES = frozenset({".bak", ".db", ".log", ".sqlite", ".sqlite3", ".swp", ".tmp"})
_GENERATED_ROOT_RESERVED_NAMES = frozenset(
    {
        "bun.lock",
        "bun.lockb",
        "index.html",
        "npm-shrinkwrap.json",
        "package-lock.json",
        "package.json",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "tsconfig.app.json",
        "tsconfig.json",
        "tsconfig.node.json",
        "vite.config.js",
        "vite.config.ts",
        "yarn.lock",
    }
)


class ReconstructionGenerationError(ValueError):
    """The pinned generation inputs or generated archive are invalid."""


@dataclass(frozen=True, slots=True)
class GenerationLineage:
    job_id: UUID
    parent_project_id: UUID
    source_manifest_sha256: str
    report_id: UUID
    report_revision: int
    report_sha256: str
    report_payload_schema_version: int
    report_canonicalization_version: int
    plan_id: UUID
    plan_revision: int
    plan_sha256: str
    plan_payload_schema_version: int
    plan_canonicalization_version: int
    strategy: str


@dataclass(frozen=True, slots=True)
class GeneratedProjectBuild:
    files: dict[str, bytes]
    manifest: dict[str, Any]
    manifest_bytes: bytes
    manifest_sha256: str
    archive_bytes: bytes
    archive_sha256: str
    generator_version: str


class _ReferenceCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[str] = []

    def handle_starttag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._collect(attrs)

    def handle_startendtag(self, _tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._collect(attrs)

    def _collect(self, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name.casefold() in {"action", "href", "poster", "src"} and value:
                self.references.append(value.strip())


@dataclass(slots=True)
class _HTMLNode:
    tag: str | None
    attributes: list[tuple[str, str | None]]
    children: list[_HTMLNode | str]


class _StaticHTMLParser(HTMLParser):
    _VOID_TAGS = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _HTMLNode(None, [], [])
        self.stack = [self.root]
        self.stylesheets: list[str] = []
        self.title_parts: list[str] = []
        self._inside_head = False
        self._inside_title = False
        self.requires_source_document = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized_tag = tag.casefold()
        attributes = [(name.casefold(), value) for name, value in attrs]
        attributes_by_name = dict(attributes)
        if any(name.startswith("on") for name, _ in attributes):
            self.requires_source_document = True
        style_value = attributes_by_name.get("style")
        if style_value and "url(" in style_value.casefold():
            self.requires_source_document = True
        if normalized_tag == "head":
            self._inside_head = True
            return
        if normalized_tag == "title" and self._inside_head:
            self._inside_title = True
            return
        if self._inside_head:
            if normalized_tag in {"script", "style"}:
                self.requires_source_document = True
            if (
                normalized_tag == "link"
                and "stylesheet" in (attributes_by_name.get("rel") or "").casefold()
            ):
                stylesheet = attributes_by_name.get("href")
                if stylesheet:
                    self.stylesheets.append(stylesheet)
            return
        if normalized_tag in {"html", "body"}:
            return
        if normalized_tag in {"script", "style", "form"}:
            self.requires_source_document = True

        node = _HTMLNode(normalized_tag, attrs, [])
        self.stack[-1].children.append(node)
        if normalized_tag not in self._VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.casefold() not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        normalized_tag = tag.casefold()
        if normalized_tag == "head":
            self._inside_head = False
            self._inside_title = False
            return
        if normalized_tag == "title" and self._inside_head:
            self._inside_title = False
            return
        if self._inside_head or normalized_tag in {"html", "body"}:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == normalized_tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._inside_title:
            self.title_parts.append(data)
        elif not self._inside_head and data:
            self.stack[-1].children.append(data)


_JSX_ATTRIBUTE_NAMES = {
    "accept-charset": "acceptCharset",
    "allowfullscreen": "allowFullScreen",
    "autofocus": "autoFocus",
    "autocomplete": "autoComplete",
    "charset": "charSet",
    "class": "className",
    "colspan": "colSpan",
    "crossorigin": "crossOrigin",
    "for": "htmlFor",
    "http-equiv": "httpEquiv",
    "maxlength": "maxLength",
    "readonly": "readOnly",
    "rowspan": "rowSpan",
    "srcset": "srcSet",
    "tabindex": "tabIndex",
    "usemap": "useMap",
    "xlink:href": "xlinkHref",
    "xml:lang": "xmlLang",
}
_JSX_BOOLEAN_ATTRIBUTES = frozenset(
    {
        "allowfullscreen",
        "async",
        "autofocus",
        "autoplay",
        "checked",
        "controls",
        "default",
        "defer",
        "disabled",
        "formnovalidate",
        "hidden",
        "ismap",
        "loop",
        "multiple",
        "muted",
        "nomodule",
        "novalidate",
        "open",
        "playsinline",
        "readonly",
        "required",
        "reversed",
        "selected",
    }
)


def _resolve_local_reference(source_path: str, reference: str) -> str | None:
    parsed = urlsplit(reference)
    if parsed.scheme or parsed.netloc or not parsed.path:
        return None
    path = unquote(parsed.path)
    if path.startswith("/"):
        candidate = path.lstrip("/")
    else:
        candidate = (PurePosixPath(source_path).parent / path).as_posix()
    normalized = PurePosixPath(candidate)
    if normalized.is_absolute() or any(segment == ".." for segment in normalized.parts):
        collapsed = posixpath.normpath(candidate)
        if collapsed in {".", ".."} or collapsed.startswith("../") or collapsed.startswith("/"):
            return None
        candidate = collapsed
    try:
        return normalize_output_path(candidate)
    except ReconstructionPlanningError:
        return None


def _rewrite_local_reference(
    source_path: str,
    reference: str,
    source_files: Mapping[str, bytes],
    route_by_source: Mapping[str, str],
) -> str:
    target_path = _resolve_local_reference(source_path, reference)
    if target_path is None:
        return reference
    parsed = urlsplit(reference)
    page_route = route_by_source.get(target_path)
    if page_route is not None:
        replacement_path = page_route
    elif target_path in source_files:
        replacement_path = f"/source/{target_path}"
    else:
        return reference
    return urlunsplit(
        (
            "",
            "",
            quote(replacement_path, safe="/-._~"),
            parsed.query,
            parsed.fragment,
        )
    )


def _jsx_attribute_name(name: str) -> str:
    normalized = name.casefold()
    if normalized in _JSX_ATTRIBUTE_NAMES:
        return _JSX_ATTRIBUTE_NAMES[normalized]
    if normalized.startswith(("aria-", "data-")):
        return normalized
    if ":" in normalized:
        prefix, suffix = normalized.split(":", maxsplit=1)
        return f"{prefix}{suffix[:1].upper()}{suffix[1:]}"
    parts = normalized.split("-")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def _jsx_style(value: str) -> str:
    styles: dict[str, str] = {}
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        property_name, property_value = declaration.split(":", maxsplit=1)
        normalized = property_name.strip()
        if not normalized:
            continue
        if not normalized.startswith("--"):
            parts = normalized.split("-")
            normalized = parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])
        styles[normalized] = property_value.strip()
    return json.dumps(styles, ensure_ascii=False, separators=(",", ":"))


def _render_jsx_node(
    node: _HTMLNode | str,
    *,
    source_path: str,
    source_files: Mapping[str, bytes],
    route_by_source: Mapping[str, str],
) -> str:
    if isinstance(node, str):
        return f"{{{json.dumps(node, ensure_ascii=False)}}}"
    attributes: list[str] = []
    for name, value in node.attributes:
        normalized_name = name.casefold()
        jsx_name = _jsx_attribute_name(name)
        if value is None or (normalized_name in _JSX_BOOLEAN_ATTRIBUTES and not value.strip()):
            attributes.append(jsx_name)
            continue
        if normalized_name == "style":
            attributes.append(f"style={{{_jsx_style(value)}}}")
            continue
        if normalized_name in {"href", "src", "poster"}:
            value = _rewrite_local_reference(
                source_path,
                value,
                source_files,
                route_by_source,
            )
        attributes.append(f"{jsx_name}={{{json.dumps(value, ensure_ascii=False)}}}")
    attribute_text = f" {' '.join(attributes)}" if attributes else ""
    if node.tag in _StaticHTMLParser._VOID_TAGS:
        return f"<{node.tag}{attribute_text} />"
    children = "".join(
        _render_jsx_node(
            child,
            source_path=source_path,
            source_files=source_files,
            route_by_source=route_by_source,
        )
        for child in node.children
    )
    return f"<{node.tag}{attribute_text}>{children}</{node.tag}>"


def _validate_hash(value: str, label: str) -> None:
    if not isinstance(value, str) or _SHA256_PATTERN.fullmatch(value) is None:
        raise ReconstructionGenerationError(f"{label} must be a lowercase SHA-256 digest.")


def _validate_lineage(
    lineage: GenerationLineage,
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
) -> None:
    _validate_hash(lineage.source_manifest_sha256, "Source manifest hash")
    _validate_hash(lineage.report_sha256, "Analysis report hash")
    _validate_hash(lineage.plan_sha256, "Reconstruction plan hash")
    if lineage.report_revision <= 0 or lineage.plan_revision <= 0:
        raise ReconstructionGenerationError("Report and plan revisions must be positive.")
    if lineage.strategy not in {"faithful", "modernization"}:
        raise ReconstructionGenerationError("The reconstruction strategy is unsupported.")

    try:
        report_digest = canonical_artifact_sha256(
            dict(report_payload),
            payload_schema_version=lineage.report_payload_schema_version,
            canonicalization_version=lineage.report_canonicalization_version,
        )
        plan_digest = canonical_artifact_sha256(
            dict(plan_payload),
            payload_schema_version=lineage.plan_payload_schema_version,
            canonicalization_version=lineage.plan_canonicalization_version,
        )
    except (TypeError, ValueError) as error:
        raise ReconstructionGenerationError(
            "Pinned evidence cannot be canonically hashed."
        ) from error
    if report_digest != lineage.report_sha256 or plan_digest != lineage.plan_sha256:
        raise ReconstructionGenerationError("Pinned report or plan content hash does not match.")

    report_manifest = report_payload.get("source_manifest_sha256")
    if report_manifest is not None and report_manifest != lineage.source_manifest_sha256:
        raise ReconstructionGenerationError("The report references a different source manifest.")

    plan_lineage = plan_payload.get("lineage")
    if not isinstance(plan_lineage, Mapping):
        raise ReconstructionGenerationError("The plan has no verifiable report lineage.")
    expected_lineage = {
        "source_manifest_sha256": lineage.source_manifest_sha256,
        "analysis_report_id": str(lineage.report_id),
        "analysis_report_revision": lineage.report_revision,
        "analysis_report_sha256": lineage.report_sha256,
        "strategy": lineage.strategy,
    }
    job_lineage = plan_lineage.get("job_id", plan_lineage.get("reconstruction_job_id"))
    if job_lineage != str(lineage.job_id) or any(
        plan_lineage.get(key) != expected for key, expected in expected_lineage.items()
    ):
        raise ReconstructionGenerationError(
            "The plan does not reference the pinned report and job."
        )


def _normalize_source_files(source_files: Mapping[str, bytes]) -> dict[str, bytes]:
    if not isinstance(source_files, Mapping) or len(source_files) > MAX_SOURCE_FILES:
        raise ReconstructionGenerationError("Source file count exceeds the generation limit.")
    normalized: dict[str, bytes] = {}
    paths_by_casefold: dict[str, str] = {}
    total_bytes = 0
    for source_path, content in source_files.items():
        try:
            path = normalize_output_path(source_path)
        except (ReconstructionPlanningError, TypeError) as error:
            raise ReconstructionGenerationError(
                "A source path is unsafe or not normalized."
            ) from error
        if path != source_path:
            raise ReconstructionGenerationError("Source paths must already be normalized.")
        if not isinstance(content, bytes):
            raise ReconstructionGenerationError("Source contents must be immutable byte strings.")
        if len(content) > MAX_SOURCE_FILE_BYTES:
            raise ReconstructionGenerationError("A source file exceeds the generation limit.")
        collision_key = path.casefold()
        if collision_key in paths_by_casefold:
            raise ReconstructionGenerationError("Source paths collide after normalization.")
        paths_by_casefold[collision_key] = path
        if path == MANIFEST_PATH or path.startswith(".forgestruct/"):
            raise ReconstructionGenerationError(
                "Source paths cannot use the reserved manifest area."
            )
        total_bytes += len(content)
        if total_bytes > MAX_SOURCE_TOTAL_BYTES:
            raise ReconstructionGenerationError("Source bytes exceed the generation limit.")
        normalized[path] = content

    folded_paths = {path.casefold() for path in normalized}
    for path in normalized:
        parts = path.split("/")
        if any(
            "/".join(parts[:index]).casefold() in folded_paths for index in range(1, len(parts))
        ):
            raise ReconstructionGenerationError("A source path conflicts with a file directory.")
    return dict(sorted(normalized.items(), key=lambda item: (item[0].casefold(), item[0])))


def _source_exclusion_reason(path: str, content: bytes) -> str | None:
    normalized_path = path.casefold()
    parts = PurePosixPath(normalized_path).parts
    name = PurePosixPath(normalized_path).name
    suffix = PurePosixPath(normalized_path).suffix
    if any(part in _TRANSIENT_DIRECTORY_NAMES for part in parts) or suffix in _TRANSIENT_SUFFIXES:
        return "UNSAFE_RUNTIME_ARTIFACT_EXCLUDED"
    if (
        name == ".env"
        or (name.startswith(".env.") and name != ".env.example")
        or name
        in {"credentials", "credentials.json", "secrets", "secrets.json", "service-account.json"}
        or name in {"id_rsa", "id_ed25519"}
        or suffix in {".key", ".keystore", ".p12", ".pem", ".pfx"}
    ):
        return "SENSITIVE_SOURCE_FILE_EXCLUDED"
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    if any(pattern.search(text) for pattern in _SECRET_TOKEN_PATTERNS):
        return "SENSITIVE_SOURCE_CONTENT_EXCLUDED"
    for match in _SECRET_ASSIGNMENT_PATTERN.finditer(text):
        value = match.group(1).casefold()
        if value.startswith(
            (
                "process.env.",
                "import.meta.env.",
                "document.",
                "window.",
                "config.",
                "os.getenv(",
                "os.environ",
                "${",
                "your_",
                "your-",
            )
        ) or value in {"example", "placeholder", "changeme", "change_me", "test", "todo"}:
            continue
        return "SENSITIVE_SOURCE_CONTENT_EXCLUDED"
    return None


def _filter_source_files(
    source_files: Mapping[str, bytes],
) -> tuple[dict[str, bytes], list[dict[str, str]]]:
    included: dict[str, bytes] = {}
    excluded: list[dict[str, str]] = []
    for path, content in source_files.items():
        reason = _source_exclusion_reason(path, content)
        if reason is None:
            included[path] = content
        else:
            excluded.append(
                {
                    "path": path,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "reason": reason,
                }
            )
    return included, sorted(excluded, key=lambda item: (item["path"].casefold(), item["path"]))


def _stable_slug(path: str) -> str:
    stem = PurePosixPath(path).stem.casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-") or "page"
    suffix = hashlib.sha256(path.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{suffix}"


def _page_routes(
    plan_payload: Mapping[str, object], html_paths: list[str]
) -> list[tuple[str, str]]:
    planned_pages = plan_payload.get("pages", [])
    if not isinstance(planned_pages, list):
        planned_pages = []
    if not planned_pages:
        architecture = plan_payload.get("architecture")
        if isinstance(architecture, Mapping):
            candidates = architecture.get("source_entry_candidates")
            if isinstance(candidates, list):
                planned_pages = candidates
    routes_by_path: dict[str, str] = {}
    if isinstance(planned_pages, list):
        for page in planned_pages:
            if not isinstance(page, Mapping):
                continue
            source_path = page.get("source_path")
            candidate = page.get("route_candidate")
            if (
                isinstance(source_path, str)
                and source_path in html_paths
                and isinstance(candidate, str)
            ):
                parsed_route = urlsplit(candidate).path
                route = parsed_route if parsed_route.startswith("/") else f"/{parsed_route}"
                routes_by_path.setdefault(source_path, route or "/")

    routes: list[tuple[str, str]] = []
    used_routes: set[str] = set()
    for source_path in html_paths:
        planned_route = routes_by_path.get(source_path)
        if planned_route is None:
            planned_route = (
                "/"
                if PurePosixPath(source_path).name.casefold() in {"index.html", "index.htm"}
                else (f"/{PurePosixPath(source_path).with_suffix('').as_posix()}")
            )
        normalized_route = planned_route.rstrip("/") or "/"
        if normalized_route.casefold() in used_routes:
            normalized_route = (
                f"{normalized_route}-{hashlib.sha256(source_path.encode()).hexdigest()[:8]}"
            )
        used_routes.add(normalized_route.casefold())
        routes.append((source_path, normalized_route))
    return routes


def _missing_references(source_files: Mapping[str, bytes]) -> bool:
    known_paths = {path.casefold() for path in source_files}
    for source_path, content in source_files.items():
        suffix = PurePosixPath(source_path).suffix.casefold()
        references: list[str] = []
        if suffix in {".htm", ".html"}:
            try:
                collector = _ReferenceCollector()
                collector.feed(content.decode("utf-8", errors="strict"))
                references.extend(collector.references)
            except (UnicodeDecodeError, ValueError):
                continue
        elif suffix in {".css", ".scss", ".less"}:
            try:
                references.extend(_CSS_REFERENCE_PATTERN.findall(content.decode("utf-8", "strict")))
            except UnicodeDecodeError:
                continue

        for reference in references:
            parsed = urlsplit(reference)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            if parsed.path.startswith(("#", "data:")):
                continue
            normalized = _resolve_local_reference(source_path, reference)
            if normalized is None:
                return True
            if normalized.casefold() not in known_paths and PurePosixPath(parsed.path).suffix:
                return True
    return False


def _source_page_component(
    name: str,
    source_path: str,
    source_files: Mapping[str, bytes],
    route_by_source: Mapping[str, str],
) -> tuple[bytes, bool, str]:
    content = source_files[source_path]
    parser = _StaticHTMLParser()
    try:
        parser.feed(content.decode("utf-8", errors="strict"))
        parser.close()
    except (UnicodeDecodeError, ValueError):
        parser.requires_source_document = True
    fallback_title = PurePosixPath(source_path).stem
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip() or fallback_title
    serialized_title = json.dumps(title, ensure_ascii=False)
    if parser.requires_source_document:
        source_url = json.dumps(f"/source/{source_path}", ensure_ascii=False)
        component = (
            'import { useEffect } from "react";\n'
            'import { SourcePageFrame } from "../components/SourcePageFrame";\n\n'
            f"export default function {name}() {{\n"
            f"  useEffect(() => {{ document.title = {serialized_title}; }}, []);\n"
            f"  return <SourcePageFrame title={{{serialized_title}}} "
            f"sourceUrl={{{source_url}}} />;\n"
            "}\n"
        )
        return component.encode("utf-8"), True, title

    route_by_source_casefold = {path.casefold(): route for path, route in route_by_source.items()}
    stylesheet_links = []
    for stylesheet in parser.stylesheets:
        stylesheet_url = _rewrite_local_reference(
            source_path,
            stylesheet,
            source_files,
            route_by_source_casefold,
        )
        stylesheet_links.append(
            f"<link rel={{{json.dumps('stylesheet')}}} "
            f"href={{{json.dumps(stylesheet_url, ensure_ascii=False)}}} />"
        )
    markup = "".join(
        _render_jsx_node(
            child,
            source_path=source_path,
            source_files=source_files,
            route_by_source=route_by_source_casefold,
        )
        for child in parser.root.children
    )
    component = (
        'import { useEffect } from "react";\n\n'
        f"export default function {name}() {{\n"
        f"  useEffect(() => {{ document.title = {serialized_title}; }}, []);\n"
        "  return (\n    <>\n"
        f"      {' '.join(stylesheet_links)}\n"
        f"      {markup}\n"
        "    </>\n  );\n}\n"
    )
    return component.encode("utf-8"), False, title


def _limitations(
    source_files: Mapping[str, bytes],
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
    *,
    source_document_fallbacks: Sequence[str] = (),
    excluded_source_entries: Sequence[Mapping[str, str]] = (),
) -> list[str]:
    limitations: set[str] = set()
    if not any(PurePosixPath(path).suffix.casefold() in {".htm", ".html"} for path in source_files):
        limitations.add("NO_HTML_PAGE_CANDIDATE")
    if any(
        PurePosixPath(path).suffix.casefold() in {".js", ".jsx", ".mjs", ".ts", ".tsx"}
        for path in source_files
    ):
        limitations.add("SOURCE_SCRIPTS_PRESERVED_NOT_EXECUTED_DURING_GENERATION")
    if source_document_fallbacks:
        limitations.add("DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES")
    limitations.update(
        entry["reason"] for entry in excluded_source_entries if isinstance(entry.get("reason"), str)
    )
    if _missing_references(source_files):
        limitations.add("UNRESOLVED_LOCAL_SOURCE_REFERENCE")
    for key in ("limitations", "unknowns"):
        value = plan_payload.get(key)
        if isinstance(value, list) and value:
            limitations.add(f"PINNED_PLAN_{key.upper()}_REQUIRE_REVIEW")
    value = report_payload.get("limitations")
    if isinstance(value, list) and value:
        limitations.add("PINNED_ANALYSIS_LIMITATIONS_REMAIN")
    if any(
        PurePosixPath(path).name.casefold()
        in {
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "yarn.lock",
            "vite.config.js",
            "vite.config.ts",
            "webpack.config.js",
            "next.config.js",
            "next.config.ts",
        }
        for path in source_files
    ):
        limitations.add("SOURCE_BUILD_AND_PACKAGE_CONFIGURATION_NOT_EXECUTED")
    return sorted(limitations)


def _generated_scaffold(
    routes: list[tuple[str, str]], source_files: Mapping[str, bytes]
) -> tuple[dict[str, bytes], list[str]]:
    generated: dict[str, bytes] = {
        "index.html": (
            b'<!doctype html>\n<html lang="en">\n<head>\n'
            b'  <meta charset="UTF-8" />\n'
            b'  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            b"  <title>Faithful reconstruction</title>\n"
            b'</head>\n<body>\n  <div id="root"></div>\n'
            b'  <script type="module" src="/src/main.tsx"></script>\n</body>\n</html>\n'
        ),
        "package.json": (
            b'{\n  "name": "faithful-reconstruction",\n  "private": true,\n'
            b'  "version": "0.0.0",\n  "type": "module",\n  "scripts": {\n'
            b'    "dev": "vite",\n    "build": "tsc -b && vite build",\n'
            b'    "preview": "vite preview"\n  },\n  "dependencies": {\n'
            b'    "react": "18.3.1",\n    "react-dom": "18.3.1"\n  },\n'
            b'  "devDependencies": {\n    "@types/react": "18.3.12",\n'
            b'    "@types/react-dom": "18.3.1",\n'
            b'    "typescript": "5.8.3",\n    "vite": "6.0.1"\n  }\n}\n'
        ),
        "tsconfig.json": (
            b'{\n  "compilerOptions": {\n    "target": "ES2022",\n'
            b'    "useDefineForClassFields": true,\n    "lib": ["ES2022", "DOM", "DOM.Iterable"],\n'
            b'    "module": "ESNext",\n    "skipLibCheck": true,\n'
            b'    "moduleResolution": "Bundler",\n    "allowImportingTsExtensions": true,\n'
            b'    "resolveJsonModule": true,\n    "isolatedModules": true,\n'
            b'    "noEmit": true,\n    "jsx": "react-jsx",\n    "strict": true\n'
            b'  },\n  "include": ["src"]\n}\n'
        ),
        "vite.config.ts": (
            b'import { defineConfig } from "vite";\n'
            b"export default defineConfig({\n"
            b'  publicDir: "public",\n'
            b'  esbuild: { jsx: "automatic", jsxImportSource: "react" },\n'
            b"});\n"
        ),
        "src/styles.css": (
            b"html, body, #root { width: 100%; min-height: 100%; }\n"
            b".source-page { border: 0; display: block; min-height: 100vh; width: 100%; }\n"
        ),
        "src/main.tsx": (
            b'import { StrictMode } from "react";\n'
            b'import { createRoot } from "react-dom/client";\n'
            b'import App from "./App";\nimport "./styles.css";\n\n'
            b'createRoot(document.getElementById("root")!).render(\n'
            b"  <StrictMode>\n    <App />\n  </StrictMode>,\n);\n"
        ),
    }

    html_paths = sorted(
        (
            path
            for path in source_files
            if PurePosixPath(path).suffix.casefold() in {".htm", ".html"}
        ),
        key=lambda value: (value.casefold(), value),
    )
    routes = routes or [(path, "/") for path in html_paths]
    imports: list[str] = []
    route_entries: list[str] = []
    route_by_source = dict(routes)
    source_document_fallbacks: list[str] = []
    for source_path, route in routes:
        component_name = f"SourcePage{_stable_slug(source_path).replace('-', '')}"
        module_path = f"./pages/{_stable_slug(source_path)}"
        imports.append(f'import {component_name} from "{module_path}";')
        route_entries.append(f"  {json.dumps(route)}: {component_name},")
        page_component, requires_source_document, _page_title = _source_page_component(
            component_name,
            source_path,
            source_files,
            route_by_source,
        )
        generated[f"src/pages/{_stable_slug(source_path)}.tsx"] = page_component
        if requires_source_document:
            source_document_fallbacks.append(source_path)
    if source_document_fallbacks:
        generated["src/components/SourcePageFrame.tsx"] = (
            b"type SourcePageFrameProps = { title: string; sourceUrl: string };\n\n"
            b"export function SourcePageFrame({ title, sourceUrl }: SourcePageFrameProps) {\n"
            b'  return <iframe sandbox="" className="source-page" '
            b"title={title} src={sourceUrl} />;\n"
            b"}\n"
        )
    if not routes:
        generated["src/pages/UnmappedSourcePage.tsx"] = (
            b"export default function UnmappedSourcePage() {\n"
            b"  return <main><h1>Source pages require review</h1>"
            b"<p>No HTML page was available to render.</p></main>;\n}\n"
        )
        route_entries.append('  "/": UnmappedSourcePage,')
        imports.append('import UnmappedSourcePage from "./pages/UnmappedSourcePage";')

    generated["src/App.tsx"] = (
        f"{chr(10).join(imports)}\n\n"
        "const pages: Record<string, () => JSX.Element> = {\n"
        f"{chr(10).join(route_entries)}\n"
        "};\n\n"
        "export default function App() {\n"
        '  const Page = pages[window.location.pathname] ?? pages["/"];\n'
        "  return <Page />;\n"
        "}\n"
    ).encode()
    return generated, source_document_fallbacks


def build_generated_project(
    source_files: Mapping[str, bytes],
    lineage: GenerationLineage,
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
    *,
    generator_version: str = GENERATOR_VERSION,
) -> GeneratedProjectBuild:
    """Create a deterministic Vite/React wrapper preserving verified source bytes."""

    if not isinstance(generator_version, str) or not generator_version.strip():
        raise ReconstructionGenerationError("Generator version must be a non-empty string.")
    _validate_lineage(lineage, report_payload, plan_payload)
    normalized_sources, excluded_source_entries = _filter_source_files(
        _normalize_source_files(source_files)
    )
    html_paths = sorted(
        (
            path
            for path in normalized_sources
            if PurePosixPath(path).suffix.casefold() in {".htm", ".html"}
        ),
        key=lambda value: (value.casefold(), value),
    )
    routes = _page_routes(plan_payload, html_paths)

    project_files, source_document_fallbacks = _generated_scaffold(routes, normalized_sources)
    limitations = _limitations(
        normalized_sources,
        report_payload,
        plan_payload,
        source_document_fallbacks=source_document_fallbacks,
        excluded_source_entries=excluded_source_entries,
    )
    for source_path, content in normalized_sources.items():
        project_files[f"public/source/{source_path}"] = content

    existing_output_paths = {path.casefold() for path in project_files}
    for source_path, content in normalized_sources.items():
        root_alias = f"public/{source_path}"
        folded_alias = root_alias.casefold()
        conflicts_with_existing = any(
            folded_alias == existing
            or folded_alias.startswith(f"{existing}/")
            or existing.startswith(f"{folded_alias}/")
            for existing in existing_output_paths
        )
        if folded_alias == "public/index.html" or conflicts_with_existing:
            limitations.append("SOURCE_ROOT_PATH_COLLISION")
            continue
        if source_path.casefold() in _GENERATED_ROOT_RESERVED_NAMES:
            limitations.append("SOURCE_CONFIGURATION_ROOT_ALIAS_BLOCKED")
            continue
        project_files[root_alias] = content
        existing_output_paths.add(folded_alias)
    limitations = sorted(set(limitations))
    readme_lines = [
        "# Reconstructed project",
        "",
        (
            "This deterministic React + TypeScript + Vite project preserves inventoried source "
            "pages, styles, scripts, and assets as static source files, rendered through a React "
            "page shell."
        ),
        "",
        "## Provenance",
        f"- Reconstruction job: `{lineage.job_id}`",
        f"- Parent project: `{lineage.parent_project_id}`",
        f"- Source manifest SHA-256: `{lineage.source_manifest_sha256}`",
        (
            f"- Analysis report: `{lineage.report_id}` revision {lineage.report_revision} "
            f"(`{lineage.report_sha256}`)"
        ),
        (
            f"- Reconstruction plan: `{lineage.plan_id}` revision {lineage.plan_revision} "
            f"(`{lineage.plan_sha256}`)"
        ),
        f"- Strategy: `{lineage.strategy}`",
        f"- Generator: `{generator_version}`",
        "",
        "## Limitations and review items",
    ]
    if limitations:
        readme_lines.extend(f"- `{limitation}`" for limitation in limitations)
    else:
        readme_lines.append(
            "- Static evidence cannot establish runtime behavior or production readiness."
        )
    readme_lines.extend(
        [
            (
                "- Original source build configurations and package scripts are not executed or "
                "trusted."
            ),
            "- Source JavaScript is preserved as uploaded content; generation does not execute it.",
            "- Packaging success is not a production-readiness or behavioral-equivalence claim.",
            "",
        ]
    )
    if excluded_source_entries:
        readme_lines.extend(["", "## Excluded source entries"])
        readme_lines.extend(
            f"- `{entry['path']}` (SHA-256 `{entry['sha256']}`): `{entry['reason']}`"
            for entry in excluded_source_entries
        )
    project_files["README.md"] = "\n".join(readme_lines).encode("utf-8")

    canonical_files: dict[str, dict[str, object]] = {}
    for path, content in sorted(
        project_files.items(), key=lambda item: (item[0].casefold(), item[0])
    ):
        normalized_path = normalize_output_path(path)
        canonical_files[normalized_path] = {
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "generator_version": generator_version,
        "toolchain": {
            "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "zlib": zlib.ZLIB_VERSION,
            "zip_compression": "deflate-9",
            "frontend": {
                "@types/react": "18.3.12",
                "@types/react-dom": "18.3.1",
                "react": "18.3.1",
                "react-dom": "18.3.1",
                "typescript": "5.8.3",
                "vite": "6.0.1",
            },
        },
        "lineage": {
            "job_id": str(lineage.job_id),
            "parent_project_id": str(lineage.parent_project_id),
            "source_manifest_sha256": lineage.source_manifest_sha256,
            "analysis_report_id": str(lineage.report_id),
            "analysis_report_revision": lineage.report_revision,
            "analysis_report_sha256": lineage.report_sha256,
            "reconstruction_plan_id": str(lineage.plan_id),
            "reconstruction_plan_revision": lineage.plan_revision,
            "reconstruction_plan_sha256": lineage.plan_sha256,
            "strategy": lineage.strategy,
        },
        "files": canonical_files,
        "limitations": limitations,
        "excluded_source_entries": excluded_source_entries,
    }
    manifest_bytes = json.dumps(
        manifest,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    archive_files = dict(project_files)
    archive_files[MANIFEST_PATH] = manifest_bytes
    archive_buffer = io.BytesIO()
    try:
        with ZipFile(
            archive_buffer,
            mode="w",
            compression=ZIP_DEFLATED,
            compresslevel=9,
            strict_timestamps=True,
        ) as archive:
            for path, content in sorted(
                archive_files.items(), key=lambda item: (item[0].casefold(), item[0])
            ):
                info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                info.compress_type = ZIP_DEFLATED
                archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    except (OSError, ValueError, BadZipFile) as error:
        raise ReconstructionGenerationError(
            "The deterministic project archive could not be built."
        ) from error

    archive_bytes = archive_buffer.getvalue()
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ReconstructionGenerationError("The generated archive exceeds the size limit.")
    result = GeneratedProjectBuild(
        files=archive_files,
        manifest=manifest,
        manifest_bytes=manifest_bytes,
        manifest_sha256=manifest_sha256,
        archive_bytes=archive_bytes,
        archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
        generator_version=generator_version,
    )
    verify_generated_project_archive(result.archive_bytes, result.manifest)
    return result


def build_generated_project_from_inventory(
    inventory: ReconstructionInventoryResult,
    lineage: GenerationLineage,
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
    *,
    generator_version: str = GENERATOR_VERSION,
) -> GeneratedProjectBuild:
    """Build from the exact complete byte capture returned by pinned source inventory."""

    if (
        inventory.reconstruction_job_id != lineage.job_id
        or inventory.manifest_sha256 != lineage.source_manifest_sha256
    ):
        raise ReconstructionGenerationError("Inventory does not match the pinned job manifest.")
    expected_entries = {
        (entry.file_asset_id, entry.source_entry_path, entry.logical_path): entry
        for entry in inventory.entries
    }
    contents: dict[tuple[UUID, str, str], bytes] = {}
    for source_content in inventory.contents:
        key = (
            source_content.file_asset_id,
            source_content.source_entry_path,
            source_content.logical_path,
        )
        entry = expected_entries.get(key)
        if entry is None or key in contents:
            raise ReconstructionGenerationError(
                "Captured source bytes do not match inventory entries."
            )
        if (
            source_content.size_bytes != entry.size_bytes
            or source_content.sha256 != entry.sha256
            or len(source_content.content) != entry.size_bytes
            or hashlib.sha256(source_content.content).hexdigest() != entry.sha256
        ):
            raise ReconstructionGenerationError(
                "Captured source bytes failed inventory hash checks."
            )
        contents[key] = source_content.content
    if set(contents) != set(expected_entries):
        raise ReconstructionGenerationError("The source byte capture is incomplete.")

    source_files: dict[str, bytes] = {}
    for key, content in contents.items():
        logical_path = key[2]
        if logical_path in source_files:
            raise ReconstructionGenerationError(
                "Multiple source assets collide in the logical namespace."
            )
        source_files[logical_path] = content
    return build_generated_project(
        source_files,
        lineage,
        report_payload,
        plan_payload,
        generator_version=generator_version,
    )


def archive_size(archive: bytes | Path) -> int:
    return len(archive) if isinstance(archive, bytes) else archive.stat().st_size


def open_archive(archive: bytes | Path) -> ZipFile:
    return ZipFile(io.BytesIO(archive) if isinstance(archive, bytes) else archive, "r")


def digest_member(archive: ZipFile, member: ZipInfo) -> tuple[int, str]:
    """Return the size and SHA-256 of a member while holding only one block of it in memory."""

    digest = hashlib.sha256()
    size = 0
    with archive.open(member) as content:
        while block := content.read(1024 * 1024):
            digest.update(block)
            size += len(block)
    return size, digest.hexdigest()


def verify_generated_project_archive(
    archive_bytes: bytes | Path, manifest: Mapping[str, object]
) -> None:
    """Verify archive paths, file types, canonical manifest, and every file digest."""

    if (
        not isinstance(archive_bytes, bytes | Path)
        or archive_size(archive_bytes) > MAX_ARCHIVE_BYTES
    ):
        raise ReconstructionGenerationError("The project archive is missing or oversized.")
    expected_files = manifest.get("files")
    if not isinstance(expected_files, Mapping) or len(expected_files) > MAX_SOURCE_FILES + 32:
        raise ReconstructionGenerationError("The canonical project manifest is malformed.")
    canonical_manifest = json.dumps(
        dict(manifest),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    try:
        with open_archive(archive_bytes) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_ENTRIES:
                raise ReconstructionGenerationError(
                    "The project archive contains too many entries."
                )
            names: dict[str, str] = {}
            actual_files: dict[str, tuple[int, str]] = {}
            total_bytes = 0
            for member in members:
                try:
                    path = normalize_output_path(member.filename)
                except (ReconstructionPlanningError, TypeError) as error:
                    raise ReconstructionGenerationError(
                        "The archive contains an unsafe path."
                    ) from error
                if path != member.filename or path.casefold() in names:
                    raise ReconstructionGenerationError("The archive contains duplicate paths.")
                names[path.casefold()] = path
                mode = (member.external_attr >> 16) & 0xFFFF
                mode_type = stat.S_IFMT(mode)
                if mode_type not in {0, stat.S_IFREG}:
                    raise ReconstructionGenerationError(
                        "The archive contains a symlink or special file."
                    )
                if (
                    member.is_dir()
                    or member.flag_bits & 0x1
                    or member.file_size > MAX_SOURCE_FILE_BYTES
                ):
                    raise ReconstructionGenerationError(
                        "The archive contains an unsupported member."
                    )
                total_bytes += member.file_size
                if total_bytes > MAX_SOURCE_TOTAL_BYTES + 2 * 1024 * 1024:
                    raise ReconstructionGenerationError(
                        "The archive expands beyond the safety limit."
                    )
                try:
                    actual = digest_member(archive, member)
                except (BadZipFile, OSError, RuntimeError) as error:
                    raise ReconstructionGenerationError(
                        "The archive contains corrupt member data."
                    ) from error
                if actual[0] != member.file_size:
                    raise ReconstructionGenerationError("An archive member size is inconsistent.")
                actual_files[path] = actual
            folded_members = set(names)
            if any(
                "/".join(path.split("/")[:index]).casefold() in folded_members
                for path in names.values()
                for index in range(1, len(path.split("/")))
            ):
                raise ReconstructionGenerationError(
                    "The archive contains a file-directory collision."
                )
    except ReconstructionGenerationError:
        raise
    except (BadZipFile, OSError, ValueError) as error:
        raise ReconstructionGenerationError("The project archive is malformed.") from error

    if actual_files.pop(MANIFEST_PATH, None) != (
        len(canonical_manifest),
        hashlib.sha256(canonical_manifest).hexdigest(),
    ):
        raise ReconstructionGenerationError("The embedded project manifest is not canonical.")
    if set(actual_files) != set(expected_files):
        raise ReconstructionGenerationError("Archive files do not match the canonical manifest.")
    for path, metadata in expected_files.items():
        if not isinstance(path, str) or not isinstance(metadata, Mapping):
            raise ReconstructionGenerationError("A project manifest file entry is malformed.")
        try:
            normalized_path = normalize_output_path(path)
        except (ReconstructionPlanningError, TypeError) as error:
            raise ReconstructionGenerationError(
                "The manifest contains an unsafe file path."
            ) from error
        expected_digest = metadata.get("sha256")
        expected_size = metadata.get("size_bytes")
        if not isinstance(expected_digest, str):
            raise ReconstructionGenerationError("A manifest file hash is malformed.")
        _validate_hash(expected_digest, "Manifest file hash")
        actual_file = actual_files.get(normalized_path)
        if actual_file is None or actual_file[0] != expected_size:
            raise ReconstructionGenerationError("A manifest file size does not match the archive.")
        if actual_file[1] != expected_digest:
            raise ReconstructionGenerationError("A manifest file hash does not match the archive.")
