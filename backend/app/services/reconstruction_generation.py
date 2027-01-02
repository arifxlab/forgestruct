"""Deterministic source-preserving React project generation."""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import stat
import sys
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_page_rendering import (
    SOURCE_PAGE_FRAME,
    SOURCE_PAGE_RUNTIME,
    PageMarkup,
    RenderedPage,
    UnsupportedPage,
    convert_page,
    page_address,
    render_frame_page,
    resolve_local_reference,
    shared_region_name,
    source_page_title,
    write_shared_region,
)
from backend.app.services.reconstruction_planning import (
    ReconstructionPlanningError,
    normalize_output_path,
)
from backend.app.services.reconstruction_publication import (
    PAGE_SUFFIXES,
    PATH_COLLISION,
    SERVER_SIDE_SOURCE,
    UNUSED_FILE,
    classify_source_files,
    fixed_exclusion,
    has_runnable_script,
    has_scripts,
    hides_generated_output,
    inert_copy_closure,
    loads_react_modules,
    shows_content_without_scripts,
    unpublished_entries,
    unused_directory,
)

if TYPE_CHECKING:
    from backend.app.services.reconstruction_inventory import ReconstructionInventoryResult

GENERATOR_VERSION = "m12.9.1"
# validation/runner.js and Dockerfile.validation-executor must pin the same versions.
GENERATED_DEPENDENCIES = {"react": "18.3.1", "react-dom": "18.3.1"}
GENERATED_DEV_DEPENDENCIES = {
    "@types/react": "18.3.12",
    "@types/react-dom": "18.3.1",
    "typescript": "5.8.3",
    "vite": "6.4.6",
}
REPAIRED_PAGE_REASON = "REPAIRED_AFTER_FAILED_VALIDATION"
_RENDERING_DESCRIPTIONS = {
    "react_markup": "rebuilt as a React component",
    "react_source": "your React source, rebuilt with the pinned toolchain",
    "source_document_frame": "shown as an inert copy of the source page, without its scripts",
}
MANIFEST_PATH = ".forgestruct/manifest.json"
PACKAGE_NAMES = {
    "faithful": "faithful-reconstruction",
    "modernization": "modernized-reconstruction",
}
MAX_SOURCE_FILES = 10_000
MAX_SOURCE_FILE_BYTES = 32 * 1024 * 1024
MAX_SOURCE_TOTAL_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = MAX_SOURCE_FILES + 64

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_CSS_REFERENCE_PATTERN = re.compile(r"url\(\s*['\"]?([^'\")]+)", re.IGNORECASE)
_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|refresh[_-]?token|password)"
    r"\b(?P<key_quote>['\"]?)\s*[:=]\s*(?P<quote>['\"]?)(?P<value>[A-Za-z0-9._~+/=-]{16,})"
)
_PRIVATE_KEY_PATTERN = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
_SECRET_TOKEN_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{24,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
)
_SECRET_REFERENCE_PREFIXES = (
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
_SECRET_PLACEHOLDERS = frozenset(
    {"example", "placeholder", "changeme", "change_me", "test", "todo"}
)
_CODE_SUFFIXES = frozenset({".cjs", ".js", ".jsx", ".mjs", ".ts", ".tsx"})
_REDACTED_VALUE = "[redacted]"
_TRANSIENT_DIRECTORY_NAMES = frozenset(
    {".git", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "__pycache__", "node_modules"}
)
_TRANSIENT_SUFFIXES = frozenset({".bak", ".db", ".log", ".sqlite", ".sqlite3", ".swp", ".tmp"})


class ReconstructionGenerationError(ValueError):
    """The pinned generation inputs or generated archive are invalid."""


class ReconstructionSourceRejectedError(ReconstructionGenerationError):
    """No usable project can be published for this source, and a retry cannot change that.

    The message is written for the person who uploaded the source.
    """

    def __init__(self, error_code: str, message: str) -> None:
        # The stored message has a fixed size, and a file name in it can be long.
        super().__init__(message if len(message) <= 1000 else f"{message[:999]}…")
        self.error_code = error_code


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
    unusable: ReconstructionSourceRejectedError | None = None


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


def _is_secret_assignment(match: re.Match[str], text: str, *, is_code: bool) -> bool:
    value = match["value"].casefold()
    if value.startswith(_SECRET_REFERENCE_PREFIXES) or value in _SECRET_PLACEHOLDERS:
        return False
    has_digit = any(character.isdigit() for character in value)
    if match["key_quote"]:
        # Text catalogs also use these words as keys, for example for the label of a field.
        return bool(match["quote"]) and has_digit
    if is_code and not match["quote"]:
        # In a script, a bare word is a variable or a call, for example passwordField.value.trim().
        follows = text[match.end() : match.end() + 1]
        return has_digit and "." not in value and follows not in {"(", "["}
    return True


def _source_exclusion_reason(path: str) -> str | None:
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
    return None


def _redact_secrets(path: str, content: bytes) -> tuple[bytes, int] | None:
    """Replace secret-like values, or return None if the file can only be left out.

    A page needs the rest of a script that holds one secret, so only the value is replaced. A
    private key, and a bare word in a script, cannot be replaced without breaking the file.
    """

    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return content, 0
    if _PRIVATE_KEY_PATTERN.search(text):
        return None
    suffix = PurePosixPath(path).suffix.casefold()
    is_script = suffix in _CODE_SUFFIXES
    secrets = [
        match
        for match in _SECRET_ASSIGNMENT_PATTERN.finditer(text)
        if _is_secret_assignment(match, text, is_code=is_script or suffix in PAGE_SUFFIXES)
    ]
    if is_script and any(not match["quote"] for match in secrets):
        return None
    for match in reversed(secrets):
        text = text[: match.start("value")] + _REDACTED_VALUE + text[match.end("value") :]
    redactions = len(secrets)
    for pattern in _SECRET_TOKEN_PATTERNS:
        text, count = pattern.subn(_REDACTED_VALUE, text)
        redactions += count
    return (text.encode("utf-8"), redactions) if redactions else (content, 0)


def _filter_source_files(
    source_files: Mapping[str, bytes],
) -> tuple[dict[str, bytes], list[dict[str, str]], dict[str, int]]:
    included: dict[str, bytes] = {}
    excluded: dict[str, str] = {}
    redacted: dict[str, int] = {}
    for path, content in source_files.items():
        if reason := _source_exclusion_reason(path):
            excluded[path] = reason
            continue
        result = _redact_secrets(path, content)
        if result is None:
            excluded[path] = "SENSITIVE_SOURCE_CONTENT_EXCLUDED"
            continue
        included[path], redactions = result
        if redactions:
            redacted[path] = redactions
    return included, unpublished_entries(source_files, excluded), redacted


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
            normalized = resolve_local_reference(source_path, reference)
            if normalized is None:
                return True
            if normalized.casefold() not in known_paths and PurePosixPath(parsed.path).suffix:
                return True
    return False


def _limitations(
    source_files: Mapping[str, bytes],
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
    *,
    excluded_source_entries: Sequence[Mapping[str, str]] = (),
) -> list[str]:
    limitations: set[str] = set()
    if any(
        PurePosixPath(path).suffix.casefold() in {".js", ".jsx", ".mjs", ".ts", ".tsx"}
        for path in source_files
    ):
        limitations.add("SOURCE_SCRIPTS_PRESERVED_NOT_EXECUTED_DURING_GENERATION")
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


_MODULE_SPECIFIER = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)["']([^"'\n]+)["']"""
)
_STYLE_REFERENCE = re.compile(r"""(?:@import\s+|url\(\s*)["']?([^"')\s]+)""", re.IGNORECASE)
_SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
_HTML_LANG = re.compile(r"<html\b[^>]*\blang\s*=\s*[\"']?([A-Za-z0-9-]{1,35})", re.IGNORECASE)
_MODULE_SUFFIXES = (".tsx", ".ts", ".jsx", ".js", ".mjs")
_SUPPORTED_PACKAGES = frozenset({"react", "react/jsx-runtime", "react-dom", "react-dom/client"})
_SHARED_REGION_TAGS = frozenset({"header", "nav", "footer", "aside"})
_APPLICATION_TYPES = b"""declare module "*.css";
declare module "*.module.css" {
  const classes: Readonly<Record<string, string>>;
  export default classes;
}
declare module "*.svg" { const url: string; export default url; }
declare module "*.png" { const url: string; export default url; }
declare module "*.jpg" { const url: string; export default url; }
declare module "*.jpeg" { const url: string; export default url; }
declare module "*.gif" { const url: string; export default url; }
declare module "*.webp" { const url: string; export default url; }
declare module "*.avif" { const url: string; export default url; }
declare module "*.ico" { const url: string; export default url; }
declare module "*.woff" { const url: string; export default url; }
declare module "*.woff2" { const url: string; export default url; }
interface ImportMeta { readonly env: Readonly<Record<string, string | boolean | undefined>>; }
"""


@dataclass(frozen=True, slots=True)
class _SourceApplication:
    """A source project that is already a module application, and whether it can be rebuilt."""

    source_path: str
    entry: str
    files: dict[str, bytes]
    unsupported: tuple[str, ...]
    uses_react: bool


@dataclass(slots=True)
class _Scaffold:
    files: dict[str, bytes]
    pages: list[dict[str, str]] = field(default_factory=list)
    limitations: set[str] = field(default_factory=set)
    modernization_changes: list[dict[str, object]] = field(default_factory=list)
    is_source_application: bool = False
    unsupported_modules: tuple[str, ...] = ()
    react_page: str | None = None


def _resolve_module(
    importer: str, specifier: str, base: str, source_files: Mapping[str, bytes]
) -> str | None:
    if specifier.startswith("/"):
        target = resolve_local_reference(f"{base}index.html", specifier.lstrip("/"))
    else:
        target = resolve_local_reference(importer, specifier)
    if target is None or "?" in specifier:
        return None
    candidates = [target]
    candidates += [f"{target}{suffix}" for suffix in _MODULE_SUFFIXES]
    candidates += [f"{target}/index{suffix}" for suffix in _MODULE_SUFFIXES]
    return next((path for path in candidates if path in source_files), None)


def _find_source_application(
    html_paths: Sequence[str], source_files: Mapping[str, bytes]
) -> _SourceApplication | None:
    """Return the one module application of the project.

    Other HTML files do not hide it. The build of such a project makes only the page of its
    application, and copies the files in ``public/``.
    """

    found = [
        application
        for path in html_paths
        if (application := _source_application(path, source_files)) is not None
    ]
    return found[0] if len(found) == 1 else None


def _source_application(
    source_path: str, source_files: Mapping[str, bytes]
) -> _SourceApplication | None:
    """Follow the imports of a single-page module application from its entry script.

    Only the modules that the entry reaches are part of the application. A project that imports
    anything except React or its own files cannot be rebuilt, because the trusted toolchain
    installs no other package.
    """

    base = source_path[: source_path.rfind("/") + 1]
    markup = source_files[source_path].decode("utf-8", "replace")
    entries: list[str] = []
    for match in _SCRIPT_TAG.finditer(markup):
        source = re.search(r"\bsrc\s*=\s*[\"']?([^\"'\s>]+)", match.group(1), re.IGNORECASE)
        if source and re.search(r"\btype\s*=\s*[\"']?module\b", match.group(1), re.IGNORECASE):
            entry = _resolve_module(source_path, source.group(1), base, source_files)
            if entry is not None:
                entries.append(entry)
    if len(entries) != 1:
        return None

    reached: dict[str, bytes] = {}
    unsupported: set[str] = set()
    uses_react = False
    needs_build = not entries[0].endswith((".js", ".mjs"))
    pending = [entries[0]]
    while pending:
        path = pending.pop()
        if path in reached:
            continue
        reached[path] = source_files[path]
        suffix = PurePosixPath(path).suffix.casefold()
        if suffix not in {*_MODULE_SUFFIXES, ".css"}:
            continue
        needs_build = needs_build or suffix not in {".js", ".mjs"}
        text = source_files[path].decode("utf-8", "replace")
        pattern = _STYLE_REFERENCE if suffix == ".css" else _MODULE_SPECIFIER
        for specifier in pattern.findall(text):
            if suffix == ".css" and (
                urlsplit(specifier).scheme or specifier.startswith(("/", "#"))
            ):
                continue
            if suffix != ".css" and not specifier.startswith((".", "/")):
                needs_build = True
                uses_react = uses_react or specifier in _SUPPORTED_PACKAGES
                if specifier not in _SUPPORTED_PACKAGES:
                    unsupported.add(specifier)
                continue
            target = _resolve_module(path, specifier, base, source_files)
            if target is None or not target.startswith(f"{base}src/"):
                unsupported.add(specifier)
            else:
                pending.append(target)
    if not needs_build:
        return None
    if not entries[0].startswith(f"{base}src/"):
        unsupported.add(entries[0])
    files = {path.removeprefix(base): content for path, content in reached.items()}
    public = f"{base}public/"
    occupied = {"index.html", *(path.casefold() for path in files)}
    for path, content in source_files.items():
        # Everything in this directory is public already, except what a web server would not send.
        if (
            path.startswith(public)
            and fixed_exclusion(path) is None
            and not hides_generated_output(path.removeprefix(public), occupied)
        ):
            files[path.removeprefix(base)] = content
    return _SourceApplication(
        source_path, entries[0].removeprefix(base), files, tuple(sorted(unsupported)), uses_react
    )


def _index_html(
    title: str, entry: str, *, language: str | None = None, viewport: bool = False
) -> bytes:
    meta = (
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        if viewport
        else ""
    )
    declared_language = f' lang="{html.escape(language)}"' if language else ""
    return (
        f"<!doctype html>\n<html{declared_language}>\n<head>\n"
        f'  <meta charset="UTF-8" />\n{meta}'
        f"  <title>{html.escape(title)}</title>\n"
        '</head>\n<body>\n  <div id="root"></div>\n'
        f'  <script type="module" src="/{html.escape(entry)}"></script>\n</body>\n</html>\n'
    ).encode()


def _vite_config(page_files: Sequence[str] = ()) -> bytes:
    """Return the build configuration. validation/runner.js accepts only this template.

    A web server without a fallback rule answers an address only if there is a file for it. So the
    build writes the application at the original address of every page.
    """

    names = json.dumps(list(page_files), ensure_ascii=False, separators=(",", ":"))
    return (
        'import { defineConfig } from "vite";\n\n'
        "// The original addresses of the pages. The build writes the application to each,\n"
        "// so that links and bookmarks work on any web server.\n"
        f"const pageFiles: string[] = {names};\n\n"
        "export default defineConfig({\n"
        '  publicDir: "public",\n'
        '  esbuild: { jsx: "automatic", jsxImportSource: "react" },\n'
        "  plugins: [\n"
        "    {\n"
        '      name: "page-files",\n'
        '      enforce: "post",\n'
        "      generateBundle(_options, bundle) {\n"
        '        const page = bundle["index.html"];\n'
        '        if (page?.type !== "asset") throw new Error("index.html was not built.");\n'
        "        for (const fileName of pageFiles) {\n"
        '          this.emitFile({ type: "asset", fileName, source: page.source });\n'
        "        }\n"
        "      },\n"
        "    },\n"
        "  ],\n"
        "});\n"
    ).encode()


def _application_scaffold(
    application: _SourceApplication, source_files: Mapping[str, bytes], generated: dict[str, bytes]
) -> _Scaffold:
    markup = source_files[application.source_path]
    language = _HTML_LANG.search(markup.decode("utf-8", "replace"))
    generated["index.html"] = _index_html(
        source_page_title(application.source_path, markup),
        application.entry,
        language=language.group(1) if language else None,
        viewport=True,
    )
    generated.update(application.files)
    generated["src/forgestruct-env.d.ts"] = _APPLICATION_TYPES
    scaffold = _Scaffold(
        generated,
        pages=[
            {
                "source_path": application.source_path,
                "route": "/",
                "output_path": application.entry,
                "rendering": "react_source",
            }
        ],
        limitations={"SOURCE_APPLICATION_REBUILT_WITH_PINNED_REACT_VERSION"},
        is_source_application=True,
    )
    if any(path.endswith((".js", ".jsx", ".mjs")) for path in application.files):
        scaffold.limitations.add("SOURCE_JAVASCRIPT_MODULES_NOT_CONVERTED_TO_TYPESCRIPT")
    return scaffold


def _share_regions(
    converted: Mapping[str, PageMarkup], generated: dict[str, bytes]
) -> tuple[dict[tuple[str, str], str], list[dict[str, object]]]:
    """Move landmark regions that are identical on several pages into one component each."""

    sources: dict[tuple[str, str], list[str]] = {}
    for source_path, page in converted.items():
        for region in dict.fromkeys(page.regions):
            if region[0] in _SHARED_REGION_TAGS:
                sources.setdefault(region, []).append(source_path)
    shared: dict[tuple[str, str], str] = {}
    changes: list[dict[str, object]] = []
    for region, source_paths in sorted(sources.items()):
        if len(source_paths) < 2:
            continue
        name = shared_region_name(*region, set(shared.values()))
        shared[region] = name
        generated[f"src/components/{name}.tsx"] = write_shared_region(name, region[1])
        changes.append(
            {
                "change": "shared_region_component",
                "output_path": f"src/components/{name}.tsx",
                "source_paths": sorted(source_paths),
                "rationale": (
                    f"The <{region[0]}> region is identical on these pages, so one component "
                    "replaces the copies. The rendered elements do not change."
                ),
            }
        )
    return shared, changes


def _typescript_record(values: Mapping[str, str]) -> str:
    if not values:
        return "{}"
    entries = (
        f"  {json.dumps(key, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)},\n"
        for key, value in values.items()
    )
    return "{\n" + "".join(entries) + "}"


def _unusable_project(
    scaffold: _Scaffold, source_files: Mapping[str, bytes], published: Mapping[str, str]
) -> ReconstructionSourceRejectedError | None:
    """Say why the generated project would open as a blank page, and record other blank pages."""

    blank = []
    for page in scaffold.pages:
        source_path = page["source_path"]
        content = source_files[source_path]
        if page["rendering"] == "react_source":
            continue
        if page["rendering"] == "react_markup" and has_runnable_script(
            source_path, source_files, published
        ):
            continue
        # React fills this page, so what its markup holds is at most a loading message.
        filled_by_react = source_path == scaffold.react_page or loads_react_modules(content)
        if not filled_by_react and shows_content_without_scripts(content):
            continue
        blank.append(source_path)
    if not blank:
        return None
    opening = next((page for page in scaffold.pages if page["route"] == "/"), scaffold.pages[0])
    opens_blank = opening["source_path"] in blank and has_scripts(
        source_files[opening["source_path"]]
    )
    if len(blank) < len(scaffold.pages) and not opens_blank:
        scaffold.limitations.add("SOURCE_PAGE_HAS_NO_CONTENT_WITHOUT_ITS_SCRIPTS")
        return None
    if scaffold.unsupported_modules:
        names = ", ".join(scaffold.unsupported_modules[:10])
        return ReconstructionSourceRejectedError(
            "SOURCE_APPLICATION_NOT_SUPPORTED",
            f"The application in {opening['source_path']} imports modules that ForgeStruct cannot "
            f"rebuild: {names}. It supports React and the project's own files in src/. Without "
            "them the page is blank, so no project was published.",
        )
    if not has_scripts(source_files[opening["source_path"]]):
        return ReconstructionSourceRejectedError(
            "SOURCE_PAGE_BLANK",
            f"{opening['source_path']} has no visible content, so there is nothing to rebuild.",
        )
    return ReconstructionSourceRejectedError(
        "SOURCE_PAGE_BLANK",
        f"{opening['source_path']} shows nothing unless its application code runs, and ForgeStruct "
        "could not rebuild that code. No project was published, because it would open as a blank "
        "page.",
    )


def _generated_scaffold(
    routes: list[tuple[str, str]],
    source_files: Mapping[str, bytes],
    *,
    strategy: str,
    published_urls: Mapping[str, str],
    inert_directory: str,
    framed_pages: frozenset[str] = frozenset(),
) -> _Scaffold:
    package = json.dumps(
        {
            "name": PACKAGE_NAMES[strategy],
            "private": True,
            "version": "0.0.0",
            "type": "module",
            "scripts": {"dev": "vite", "build": "tsc -b && vite build", "preview": "vite preview"},
            "dependencies": GENERATED_DEPENDENCIES,
            "devDependencies": GENERATED_DEV_DEPENDENCIES,
        },
        indent=2,
    )
    generated: dict[str, bytes] = {
        "package.json": f"{package}\n".encode(),
        ".gitignore": b"node_modules/\ndist/\n*.tsbuildinfo\n",
        "tsconfig.json": (
            b'{\n  "compilerOptions": {\n    "target": "ES2022",\n'
            b'    "useDefineForClassFields": true,\n    "lib": ["ES2022", "DOM", "DOM.Iterable"],\n'
            b'    "module": "ESNext",\n    "skipLibCheck": true,\n'
            b'    "moduleResolution": "Bundler",\n    "allowImportingTsExtensions": true,\n'
            b'    "resolveJsonModule": true,\n    "isolatedModules": true,\n'
            b'    "noEmit": true,\n    "jsx": "react-jsx",\n    "strict": true\n'
            b'  },\n  "include": ["src"]\n}\n'
        ),
        "vite.config.ts": _vite_config(),
    }
    application = _find_source_application([path for path, _route in routes], source_files)
    if (
        application is not None
        and not application.unsupported
        and application.source_path not in framed_pages
    ):
        return _application_scaffold(application, source_files, generated)

    generated["vite.config.ts"] = _vite_config(
        [path for path, _route in routes if path.casefold() != "index.html"]
    )
    # A source file at the same address would replace the generated one in the development server.
    taken = {path.casefold() for path in published_urls}
    styles = "generated-styles.css" if "src/styles.css" in taken else "styles.css"
    generated[f"src/{styles}"] = (
        b"/* The root adds no box, so the source layout applies to the page as it was written. */\n"
        b"#root { display: contents; }\n"
        b".source-page { border: 0; display: block; min-height: 100vh; width: 100%; }\n"
    )
    generated["src/main.tsx"] = (
        b'import { StrictMode } from "react";\n'
        b'import { createRoot } from "react-dom/client";\n'
        b'import App from "./App";\nimport "./' + styles.encode() + b'";\n\n'
        b'createRoot(document.getElementById("root")!).render(\n'
        b"  <StrictMode>\n    <App />\n  </StrictMode>,\n);\n"
    )
    scaffold = _Scaffold(generated)
    if application is not None and application.uses_react:
        scaffold.react_page = application.source_path
    if application is not None and application.unsupported:
        scaffold.limitations.add("SOURCE_APPLICATION_USES_UNSUPPORTED_MODULES")
        scaffold.unsupported_modules = application.unsupported

    route_by_source = dict(routes)
    converted: dict[str, PageMarkup] = {}
    rendered: dict[str, RenderedPage] = {}
    names = {path: f"SourcePage{_stable_slug(path).replace('-', '')}" for path, _route in routes}
    for source_path, _route in routes:
        try:
            if source_path in framed_pages:
                raise UnsupportedPage(REPAIRED_PAGE_REASON)
            if application is not None and source_path == application.source_path:
                raise UnsupportedPage("UNSUPPORTED_MODULES")
            converted[source_path] = convert_page(
                names[source_path],
                source_path,
                source_files,
                published_urls,
                route_by_source,
                _stable_slug(source_path),
            )
        except UnsupportedPage as error:
            rendered[source_path] = render_frame_page(
                names[source_path],
                source_path,
                source_files[source_path],
                error.reason,
                inert_directory,
            )

    shared: dict[tuple[str, str], str] = {}
    is_modernization = strategy == "modernization"
    if is_modernization:
        shared, scaffold.modernization_changes = _share_regions(converted, generated)
    for source_path, page in converted.items():
        rendered[source_path] = page.write(shared)

    imports: list[str] = []
    route_entries: list[str] = []
    for source_path, route in routes:
        page_result = rendered[source_path]
        module = f"pages/{_stable_slug(source_path)}"
        name = names[source_path]
        imports.append(
            f'const {name} = lazy(() => import("./{module}"));'
            if is_modernization
            else f'import {name} from "./{module}";'
        )
        route_entries.append(f"  {json.dumps(route, ensure_ascii=False)}: {name},")
        generated[f"src/{module}.tsx"] = page_result.component
        generated.update(page_result.scripts)
        scaffold.limitations.update(page_result.limitations)
        description = {
            "source_path": source_path,
            "route": route,
            "output_path": f"src/{module}.tsx",
            "rendering": page_result.rendering,
        }
        if page_result.reason is not None:
            description["reason"] = page_result.reason
        scaffold.pages.append(description)
    renderings = {page["rendering"] for page in scaffold.pages}
    if "react_markup" in renderings:
        generated["src/lib/source-page.ts"] = SOURCE_PAGE_RUNTIME
    if "source_document_frame" in renderings:
        generated["src/components/SourcePageFrame.tsx"] = SOURCE_PAGE_FRAME
        scaffold.limitations.add("DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES")
    if is_modernization:
        scaffold.modernization_changes.append(
            {
                "change": "lazy_page_loading",
                "output_path": "src/App.tsx",
                "source_paths": sorted(route_by_source),
                "rationale": (
                    "Each page is loaded when its route is opened, so a visitor does not download "
                    "the other pages. Routes and page content do not change."
                ),
            }
        )
    home = next((path for path, route in routes if route == "/"), None)
    title = rendered[home].title if home is not None else "Reconstructed project"
    generated["index.html"] = _index_html(title, "src/main.tsx")
    header = (
        'import { type ComponentType, Suspense, lazy } from "react";\n\n'
        if is_modernization
        else 'import type { ComponentType } from "react";\n'
    )
    element = "<Suspense fallback={null}><Page /></Suspense>" if is_modernization else "<Page />"
    first_path, first_route = next((item for item in routes if item[1] == "/"), routes[0])
    source_addresses = {
        f"/{path}": route for path, route in routes if f"/{path}" not in route_by_source.values()
    }
    directories = {
        route: address for path, route in routes if (address := page_address(path, route)) != route
    }
    if first_route != "/":
        directories["/"] = page_address(first_path, first_route)
    generated["src/App.tsx"] = (
        f"{header}{chr(10).join(imports)}\n\n"
        "const pages: Record<string, ComponentType> = {\n"
        f"{chr(10).join(route_entries)}\n"
        "};\n\n"
        "/** The source files of the pages, for links and bookmarks that name the file. */\n"
        "const sourceAddresses: Record<string, string> = "
        f"{_typescript_record(source_addresses)};\n\n"
        "/** Pages that a web server opens as a directory, so relative links resolve there. */\n"
        f"const directories: Record<string, string> = {_typescript_record(directories)};\n\n"
        "function currentPath(): string {\n"
        "  const { pathname } = window.location;\n"
        "  try {\n"
        '    return decodeURIComponent(pathname).normalize("NFC");\n'
        "  } catch {\n"
        "    return pathname;\n"
        "  }\n"
        "}\n\n"
        "export default function App() {\n"
        "  const path = currentPath();\n"
        "  const directory = directories[path];\n"
        "  if (directory !== undefined) {\n"
        "    const { search, hash } = window.location;\n"
        '    window.history.replaceState(null, "", encodeURI(directory) + search + hash);\n'
        "  }\n"
        '  const route = path.replace(/\\/+$/, "") || "/";\n'
        f"  const Page = pages[route] ?? pages[sourceAddresses[route] ?? "
        f"{json.dumps(first_route, ensure_ascii=False)}];\n"
        f"  return {element};\n"
        "}\n"
    ).encode()
    return scaffold


def build_generated_project(
    source_files: Mapping[str, bytes],
    lineage: GenerationLineage,
    report_payload: Mapping[str, object],
    plan_payload: Mapping[str, object],
    *,
    generator_version: str = GENERATOR_VERSION,
    framed_pages: frozenset[str] = frozenset(),
    replaced_files: Mapping[str, bytes] | None = None,
    repairs: Sequence[Mapping[str, object]] = (),
) -> GeneratedProjectBuild:
    """Create a deterministic Vite/React project preserving verified source bytes."""

    if not isinstance(generator_version, str) or not generator_version.strip():
        raise ReconstructionGenerationError("Generator version must be a non-empty string.")
    _validate_lineage(lineage, report_payload, plan_payload)
    normalized_sources, excluded_source_entries, redacted = _filter_source_files(
        _normalize_source_files(source_files)
    )
    html_paths, assets, unpublished = classify_source_files(normalized_sources)
    html_paths.sort(key=lambda value: (value.casefold(), value))
    if not html_paths:
        raise ReconstructionSourceRejectedError(
            "NO_RECONSTRUCTABLE_PAGE",
            "The source has no HTML page to rebuild, so no project was published. Upload a web "
            "project that contains at least one .html file."
            if source_files
            else "The source is empty, so no project was published. Upload an archive that "
            "contains your project files.",
        )
    routes = _page_routes(plan_payload, html_paths)
    inert_directory = unused_directory("source", normalized_sources)
    occupied = {"index.html", "assets/", "page-scripts/", f"{inert_directory}/"}
    for _path, route in routes:
        address = route.removeprefix("/").casefold()
        occupied |= {address, f"{address}.html", f"{address}/index.html"}
    for path in [path for path in assets if hides_generated_output(path, occupied)]:
        assets.remove(path)
        unpublished[path] = PATH_COLLISION
    published_urls = {path: f"/{path}" for path in assets}

    scaffold = _generated_scaffold(
        routes,
        normalized_sources,
        strategy=lineage.strategy,
        published_urls=published_urls,
        inert_directory=inert_directory,
        framed_pages=framed_pages,
    )
    project_files = scaffold.files
    unusable = _unusable_project(scaffold, normalized_sources, published_urls)
    limitations = _limitations(
        normalized_sources,
        report_payload,
        plan_payload,
        excluded_source_entries=excluded_source_entries,
    )
    limitations.extend(scaffold.limitations)
    if framed_pages:
        limitations.append("PAGE_FRAMED_AFTER_FAILED_VALIDATION")
    for path, content in (replaced_files or {}).items():
        if not path.startswith("src/") or path not in project_files:
            raise ReconstructionGenerationError("A repair may replace only generated modules.")
        project_files[path] = content
        limitations.append("AI_ASSISTED_REPAIR_REQUIRES_REVIEW")

    if scaffold.is_source_application:
        # The modules and public files of the application are in the project already.
        application_path = scaffold.pages[0]["source_path"]
        base = application_path[: application_path.rfind("/") + 1]
        used = {f"{base}{path}" for path in project_files} | {application_path}
        unpublished = {
            path: unpublished.get(path, UNUSED_FILE)
            for path in normalized_sources
            if path not in used
            or (path in unpublished and not path.startswith((f"{base}src/", f"{base}public/")))
        }
    else:
        framed = [
            page["source_path"]
            for page in scaffold.pages
            if page["rendering"] == "source_document_frame"
        ]
        beside_copies, from_root = inert_copy_closure(
            framed, normalized_sources, {*html_paths, *assets}
        )
        at_root = set(assets)
        if len(framed) == len(scaffold.pages):
            # No rebuilt page loads anything, so the files belong next to the inert copies.
            at_root &= from_root
            beside_copies |= set(assets) - at_root
        for path in sorted(at_root):
            project_files[f"public/{path}"] = normalized_sources[path]
        for path in sorted(beside_copies):
            project_files[f"public/{inert_directory}/{path}"] = normalized_sources[path]
    reasons = set(unpublished.values())
    limitations.extend(reasons & {PATH_COLLISION, SERVER_SIDE_SOURCE})
    redacted = {path: count for path, count in redacted.items() if path not in unpublished}
    if redacted:
        limitations.append("SENSITIVE_SOURCE_VALUES_REDACTED")
    limitations = sorted(set(limitations))
    readme_lines = [
        "# Reconstructed project",
        "",
        (
            "This React + TypeScript + Vite project was rebuilt from the uploaded source. Run "
            "`npm install` and then `npm run dev`, or open the folder in a JetBrains IDE and run "
            "the `dev` script. `public` holds the images, styles, scripts, and data of the source "
            "that the pages load."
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
        "## Pages",
        *(
            f"- `{page['route']}` from `{page['source_path']}`: `{page['output_path']}` "
            f"({_RENDERING_DESCRIPTIONS[str(page['rendering'])]})"
            for page in scaffold.pages
        ),
        *(
            ["", "## Modernization changes"]
            + [
                f"- `{change['output_path']}`: {change['rationale']}"
                for change in scaffold.modernization_changes
            ]
            if scaffold.modernization_changes
            else []
        ),
        *(
            ["", "## Repairs after a failed check"]
            + [f"- {repair['summary']}" for repair in repairs]
            if repairs
            else []
        ),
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
            (
                "- The scripts of the source run unmodified in your browser when you open this "
                "project. ForgeStruct never ran them. Review them as you would the source."
            ),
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
    if redacted:
        readme_lines.extend(["", "## Redacted values"])
        readme_lines.append(
            "These files held values that look like passwords or keys. Each value was replaced by "
            f"`{_REDACTED_VALUE}`, so code that needs the value does not work until you supply it."
        )
        readme_lines.extend(f"- `{path}`: {count}" for path, count in sorted(redacted.items()))
    unpublished_source_entries = unpublished_entries(source_files, unpublished)
    if unpublished_source_entries:
        readme_lines.extend(["", "## Source files that are not in this project"])
        readme_lines.append(
            "A browser does not need these files. Code for a web server is never copied, because "
            "everything in `public` can be downloaded by every visitor."
        )
        readme_lines.extend(
            f"- `{entry['path']}`: `{entry['reason']}`" for entry in unpublished_source_entries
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
            "frontend": {**GENERATED_DEPENDENCIES, **GENERATED_DEV_DEPENDENCIES},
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
        "unpublished_source_entries": unpublished_source_entries,
        "redacted_source_entries": [
            {
                "path": path,
                "sha256": hashlib.sha256(source_files[path]).hexdigest(),
                "redactions": count,
            }
            for path, count in sorted(redacted.items())
        ],
        "pages": scaffold.pages,
    }
    if lineage.strategy == "modernization":
        manifest["modernization_changes"] = scaffold.modernization_changes
    if repairs:
        manifest["repairs"] = [dict(repair) for repair in repairs]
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
        unusable=unusable,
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
    framed_pages: frozenset[str] = frozenset(),
    replaced_files: Mapping[str, bytes] | None = None,
    repairs: Sequence[Mapping[str, object]] = (),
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
        framed_pages=framed_pages,
        replaced_files=replaced_files,
        repairs=repairs,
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
