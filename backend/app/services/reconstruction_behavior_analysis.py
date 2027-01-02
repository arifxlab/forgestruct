"""Bounded, deterministic static evidence extraction for reconstruction sources."""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import cast
from urllib.parse import unquote, urlsplit, urlunsplit

from backend.app.services.project_inventory import normalize_project_inventory_path
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventoryTextFile,
)

_ANALYZER_VERSION = "m12.4.2"
_EVIDENCE_SCHEMA_VERSION = 1
_MAX_TEXT_VALUE = 200
_MAX_HTML_CAPTURE_CHARS = 512
_MAX_HTML_CAPTURE_DEPTH = 1024
_MAX_INLINE_SCRIPT_CHARS = 262_144
_MAX_INLINE_SCRIPT_TOTAL_CHARS = 524_288
_MAX_INLINE_SCRIPTS_PER_FILE = 128
_MAX_JS_TOKENS_PER_FILE = 50_000
_SUPPORTED_SUFFIXES = frozenset({".css", ".htm", ".html", ".js", ".jsx", ".mjs", ".ts", ".tsx"})
_UNSUPPORTED_FRAMEWORK_SUFFIXES = frozenset({".svelte", ".vue"})
_SUPPORTED_JAVASCRIPT_MIME_TYPES = frozenset(
    {
        "application/ecmascript",
        "application/javascript",
        "application/x-ecmascript",
        "application/x-javascript",
        "text/ecmascript",
        "text/javascript",
        "text/javascript1.0",
        "text/javascript1.1",
        "text/javascript1.2",
        "text/javascript1.3",
        "text/javascript1.4",
        "text/javascript1.5",
        "text/jscript",
        "text/livescript",
        "text/x-ecmascript",
        "text/x-javascript",
    }
)
_SCRIPT_DATA_TYPES = frozenset({"importmap", "speculationrules"})
_HTML_SIGNAL_TAGS = frozenset(
    {
        "a",
        "article",
        "aside",
        "audio",
        "button",
        "canvas",
        "details",
        "dialog",
        "footer",
        "form",
        "header",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "img",
        "input",
        "label",
        "main",
        "nav",
        "ol",
        "option",
        "section",
        "select",
        "summary",
        "table",
        "textarea",
        "video",
    }
)
_HTML_TEXT_TAGS = frozenset({"a", "button", "h1", "h2", "h3", "label", "title"})
_HTML_CONTROL_TAGS = frozenset({"button", "input", "option", "select", "textarea"})
_JSX_EVENT_PROPERTIES = frozenset(
    {
        "onblur",
        "onchange",
        "onclick",
        "ondblclick",
        "onfocus",
        "oninput",
        "onkeydown",
        "onkeyup",
        "onmousedown",
        "onmousemove",
        "onmouseout",
        "onmouseover",
        "onmouseup",
        "onsubmit",
    }
)
_JSX_ATTRIBUTE_NAMES = frozenset(
    {"aria-label", "className", "disabled", "href", "id", "name", "src", "to", "type", "value"}
)
_LAYOUT_STYLE_PROPERTIES = frozenset(
    {
        "align-content",
        "align-items",
        "background",
        "background-color",
        "border",
        "color",
        "display",
        "flex",
        "flex-direction",
        "flex-wrap",
        "font-family",
        "font-size",
        "gap",
        "grid-template-areas",
        "grid-template-columns",
        "grid-template-rows",
        "height",
        "justify-content",
        "margin",
        "max-width",
        "min-height",
        "overflow",
        "padding",
        "position",
        "text-align",
        "width",
    }
)


class ReconstructionBehaviorAnalysisError(Exception):
    """Base error for deterministic behavior/UI evidence analysis."""


class ReconstructionBehaviorAnalysisLimitError(ReconstructionBehaviorAnalysisError):
    """The bounded behavior/UI analysis exceeded its configured deadline."""


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str
    value: str
    line: int
    column: int
    offset: int


@dataclass(frozen=True, slots=True)
class _CssRule:
    header: str
    body: str
    offset: int


@dataclass(slots=True)
class _TextCapture:
    tag: str
    line: int
    column: int
    text: str = ""


@dataclass(slots=True)
class _StyleCapture:
    text: str = ""
    line: int | None = None
    column: int | None = None


@dataclass(slots=True)
class _ScriptCapture:
    script_type: str
    line: int
    column: int
    capture_limit: int
    mode: str
    is_external: bool = False
    capture_limit_code: str | None = None
    text: str = ""
    data_line: int | None = None
    data_column: int | None = None
    has_content: bool = False
    truncated: bool = False


class _EvidenceBuilder:
    def __init__(
        self,
        *,
        max_evidence: int,
        deadline_monotonic: float,
    ) -> None:
        if max_evidence <= 0:
            raise ValueError("Maximum behavior/UI evidence must be positive.")
        self.max_evidence = max_evidence
        self.deadline_monotonic = deadline_monotonic
        self.items: list[dict[str, object]] = []
        self.evidence_ids: set[str] = set()
        self.limit_reached = False

    def check_deadline(self) -> None:
        if time.monotonic() >= self.deadline_monotonic:
            raise ReconstructionBehaviorAnalysisLimitError(
                "Behavior/UI analysis exceeded its configured time limit."
            )

    def add(
        self,
        entry: ReconstructionInventoryEntry,
        *,
        kind: str,
        claim: str,
        classification: str = "source_observed",
        evidence_basis: str,
        line: int = 1,
        column: int = 1,
        confidence: str | None = None,
        coverage: str | None = None,
        details: dict[str, object] | None = None,
        supports: tuple[str, ...] = (),
    ) -> str | None:
        self.check_deadline()
        selected_confidence = (
            confidence
            or {
                "source_observed": "high",
                "inferred": "medium",
                "unknown": "unavailable",
            }[classification]
        )
        selected_coverage = (
            coverage
            or {
                "source_observed": "high",
                "inferred": "medium",
                "unknown": "low",
            }[classification]
        )
        locator = {"line": max(line, 1), "column": max(column, 1)}
        provenance: dict[str, object] = {
            "file_asset_id": str(entry.file_asset_id),
            "source_path": entry.source_path,
            "source_entry_path": entry.source_entry_path,
            "logical_path": entry.logical_path,
            "source_sha256": entry.sha256,
            "locator": locator,
        }
        identity: dict[str, object] = {
            "evidence_schema_version": _EVIDENCE_SCHEMA_VERSION,
            "analyzer_version": _ANALYZER_VERSION,
            "kind": kind,
            "claim": claim[:_MAX_TEXT_VALUE],
            "classification": classification,
            "evidence_basis": evidence_basis[:_MAX_TEXT_VALUE],
            "provenance": provenance,
            "details": details or {},
            "supports": list(supports),
        }
        encoded = json.dumps(
            identity,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8", errors="strict")
        evidence_id = f"ev_{hashlib.sha256(encoded).hexdigest()[:32]}"
        if evidence_id in self.evidence_ids:
            return evidence_id
        if len(self.items) >= self.max_evidence:
            self.limit_reached = True
            return None
        item: dict[str, object] = {
            "evidence_id": evidence_id,
            "kind": kind,
            "claim": claim[:_MAX_TEXT_VALUE],
            "classification": classification,
            "evidence_basis": evidence_basis[:_MAX_TEXT_VALUE],
            "confidence": selected_confidence,
            "coverage": selected_coverage,
            "provenance": provenance,
        }
        if details:
            item["details"] = details
        if supports:
            item["supports"] = list(supports)
        self.items.append(item)
        self.evidence_ids.add(evidence_id)
        return evidence_id


def _safe_display(value: str, *, max_length: int = _MAX_TEXT_VALUE) -> str:
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return "[invalid reference omitted]"
    if parsed.scheme.casefold() in {"blob", "data", "file", "javascript"}:
        return f"[{parsed.scheme.casefold()} reference omitted]"
    netloc = parsed.netloc
    if "@" in netloc:
        host = parsed.hostname or ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
    display = urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    return display[:max_length]


def _resolve_local_reference(
    document_path: str,
    source_root: str,
    value: str,
    known_paths: dict[str, str],
) -> tuple[str, str | None]:
    try:
        parsed = urlsplit(value.strip())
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
        target = normalize_project_inventory_path("/".join(parts), max_depth=64)
    except (TypeError, ValueError):
        return "unsafe", None
    candidates = [target]
    if not PurePosixPath(target).suffix:
        candidates.extend(f"{target}{suffix}" for suffix in (".html", ".htm"))
        candidates.extend(f"{target}/index{suffix}" for suffix in (".html", ".htm"))
    for candidate in candidates:
        actual = known_paths.get(candidate.casefold())
        if actual is not None:
            return "resolved", actual
    return "unresolved", target


def _normalized_text(value: str, *, limit: int = _MAX_TEXT_VALUE) -> str:
    return " ".join(value.split())[:limit]


def _script_mode(script_type: str | None) -> tuple[str, str]:
    normalized_type = (script_type or "").strip().casefold()
    if not normalized_type or normalized_type == "module":
        return "javascript", normalized_type or "text/javascript"
    mime_type = normalized_type.split(";", maxsplit=1)[0].strip()
    if mime_type in _SUPPORTED_JAVASCRIPT_MIME_TYPES:
        return "javascript", mime_type
    if (
        mime_type in _SCRIPT_DATA_TYPES
        or mime_type.endswith("/json")
        or mime_type.endswith("+json")
    ):
        return "data", mime_type[:100]
    return "unsupported", mime_type[:100]


class _HTMLBehaviorParser(HTMLParser):
    def __init__(
        self,
        *,
        builder: _EvidenceBuilder,
        entry: ReconstructionInventoryEntry,
        source_root: str,
        known_paths: dict[str, str],
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.builder = builder
        self.entry = entry
        self.source_root = source_root
        self.known_paths = known_paths
        self.forms: list[str] = []
        self.controls: list[str] = []
        self.form_control_ids: list[str] = []
        self.form_depth = 0
        self.captures: list[_TextCapture] = []
        self.active_style: _StyleCapture | None = None
        self.active_script: _ScriptCapture | None = None
        self.script_captures: list[_ScriptCapture] = []
        self.inline_script_count = 0
        self.inline_script_chars = 0
        self.style_parse_issues: list[str] = []
        self.unsupported = False

    def _emit_tag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line, column = self.getpos()
        attr_map = {name.casefold(): value for name, value in attrs if value is not None}
        safe_attrs: dict[str, str] = {}
        for name in ("id", "class", "role", "aria-label", "name", "type"):
            value = attr_map.get(name)
            if value:
                safe_attrs[name] = _normalized_text(value)
        if tag in _HTML_SIGNAL_TAGS:
            self.builder.add(
                self.entry,
                kind="html_element",
                claim=f"Observed HTML <{tag}> element.",
                evidence_basis="The element is present in the inspected HTML source.",
                line=line,
                column=column + 1,
                details={"tag": tag, "attributes": safe_attrs},
            )
        if tag == "form":
            form_id = self.builder.add(
                self.entry,
                kind="form",
                claim="Observed an HTML form declaration.",
                evidence_basis="A form element is directly present in inspected HTML.",
                line=line,
                column=column + 1,
                details={
                    "method": _normalized_text(attr_map.get("method", "get")).casefold(),
                    "action": _safe_display(attr_map["action"]) if attr_map.get("action") else None,
                },
            )
            if form_id:
                self.forms.append(form_id)
            self.form_depth += 1
        if tag in _HTML_CONTROL_TAGS:
            control_id = self.builder.add(
                self.entry,
                kind="interactive_control",
                claim=f"Observed an interactive HTML <{tag}> control.",
                evidence_basis="The control is directly present in inspected HTML.",
                line=line,
                column=column + 1,
                details={
                    "tag": tag,
                    "type": _normalized_text(attr_map.get("type", "")),
                    "name": _normalized_text(attr_map.get("name", "")),
                },
            )
            if control_id:
                self.controls.append(control_id)
                if self.form_depth > 0:
                    self.form_control_ids.append(control_id)
        for name in sorted(attr_map):
            if name.startswith("on") and len(name) > 2:
                self.builder.add(
                    self.entry,
                    kind="event_binding",
                    claim=f"Observed an inline {name} event-handler attribute.",
                    evidence_basis="Inline event attribute is present; code was not executed.",
                    line=line,
                    column=column + 1,
                    details={"event_attribute": name},
                )
        if tag == "a" and attr_map.get("href"):
            href = attr_map["href"]
            status, target = _resolve_local_reference(
                self.entry.logical_path, self.source_root, href, self.known_paths
            )
            if status != "fragment_or_query":
                details: dict[str, object] = {
                    "target": _safe_display(href),
                    "status": status,
                }
                if target is not None:
                    details["resolved_path"] = target
                self.builder.add(
                    self.entry,
                    kind="navigation_link",
                    claim="Observed an HTML anchor navigation declaration.",
                    evidence_basis="The anchor and href are directly present in inspected HTML.",
                    line=line,
                    column=column + 1,
                    details=details,
                )
        if attr_map.get("style"):
            _emit_inline_style_evidence(
                attr_map["style"],
                self.entry,
                self.builder,
                tag=tag,
                line=line,
                column=column + 1,
            )
        if tag in _HTML_TEXT_TAGS:
            if len(self.captures) >= _MAX_HTML_CAPTURE_DEPTH:
                self.unsupported = True
            else:
                self.captures.append(_TextCapture(tag, line, column + 1))
        if tag == "style":
            self.active_style = _StyleCapture()
        if tag == "script":
            if self.active_script is not None:
                self._finish_script()
            mode, script_type = _script_mode(attr_map.get("type"))
            is_external = "src" in attr_map
            capture_limit = 0
            capture_limit_code = None
            if mode == "javascript" and not is_external:
                self.inline_script_count += 1
                if self.inline_script_count > _MAX_INLINE_SCRIPTS_PER_FILE:
                    capture_limit_code = "INLINE_SCRIPT_COUNT_LIMIT"
                else:
                    capture_limit = min(
                        _MAX_INLINE_SCRIPT_CHARS,
                        max(0, _MAX_INLINE_SCRIPT_TOTAL_CHARS - self.inline_script_chars),
                    )
                    if capture_limit == 0:
                        capture_limit_code = "INLINE_SCRIPT_TOTAL_CAPTURE_LIMIT"
            self.active_script = _ScriptCapture(
                script_type=script_type,
                line=line,
                column=column + 1,
                capture_limit=capture_limit,
                mode=mode,
                is_external=is_external,
                capture_limit_code=capture_limit_code,
            )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._emit_tag(tag.casefold(), attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._emit_tag(tag.casefold(), attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self.active_script is not None:
            script = self.active_script
            if data and script.data_line is None:
                line, column = self.getpos()
                script.data_line = line
                script.data_column = column + 1
            if data.strip():
                script.has_content = True
            if (
                script.mode == "javascript"
                and not script.is_external
                and script.capture_limit_code is None
            ):
                remaining = script.capture_limit - len(script.text)
                captured = data[:remaining]
                script.text += captured
                self.inline_script_chars += len(captured)
                if len(captured) < len(data):
                    script.truncated = True
                    script.capture_limit_code = "INLINE_SCRIPT_CONTENT_LIMIT"
            return
        if self.active_style is not None:
            if self.active_style.line is None:
                line, column = self.getpos()
                self.active_style.line = line
                self.active_style.column = column + 1
            self.active_style.text = (self.active_style.text + data)[:262144]
            return
        if not self.captures:
            return
        capture = self.captures[-1]
        capture.text = (capture.text + data)[:_MAX_HTML_CAPTURE_CHARS]

    def handle_endtag(self, tag: str) -> None:
        normalized_tag = tag.casefold()
        if normalized_tag == "form":
            self.form_depth = max(0, self.form_depth - 1)
        if normalized_tag == "script" and self.active_script is not None:
            self._finish_script()
        if normalized_tag == "style" and self.active_style is not None:
            line = self.active_style.line or 1
            column = self.active_style.column or 1
            parse_issue = _emit_css_evidence(
                self.active_style.text,
                self.entry,
                self.builder,
                line_offset=line - 1,
                first_line_column_offset=column - 1,
            )
            if parse_issue is not None:
                self.style_parse_issues.append(parse_issue)
            self.active_style = None
        for index in range(len(self.captures) - 1, -1, -1):
            if self.captures[index].tag != normalized_tag:
                continue
            closed = self.captures[index:]
            del self.captures[index:]
            for capture in reversed(closed):
                text = _normalized_text(capture.text)
                if text:
                    self.builder.add(
                        self.entry,
                        kind="visible_text",
                        claim=f"Observed text in HTML <{capture.tag}>: {text}",
                        evidence_basis="The text is directly present in the inspected HTML source.",
                        line=capture.line,
                        column=capture.column,
                        details={"element": capture.tag, "text": text},
                    )
                    if self.captures:
                        parent = self.captures[-1]
                        parent.text = (parent.text + text)[:_MAX_HTML_CAPTURE_CHARS]
            return

    def _finish_script(self) -> None:
        script = self.active_script
        self.active_script = None
        if script is None or not script.has_content or script.is_external:
            return
        if script.mode == "data":
            self.builder.add(
                self.entry,
                kind="script_data_block",
                claim="Observed a non-JavaScript script data block.",
                evidence_basis=(
                    "The script type identifies data, which was not lexed as JavaScript."
                ),
                line=script.line,
                column=script.column,
                details={"script_type": script.script_type},
            )
            return
        if script.mode == "unsupported":
            script.capture_limit_code = "INLINE_SCRIPT_TYPE_UNSUPPORTED"
        self.script_captures.append(script)

    def close(self) -> None:
        super().close()
        if self.active_script is not None:
            self._finish_script()
        if self.active_style is not None:
            self.handle_endtag("style")


def _line_column(source: str, offsets: list[int], offset: int) -> tuple[int, int]:
    line_index = bisect_right(offsets, offset) - 1
    return line_index + 1, offset - offsets[line_index] + 1


def _css_rules(source: str, builder: _EvidenceBuilder) -> tuple[list[_CssRule], str | None]:
    rules: list[_CssRule] = []
    stack: list[tuple[str, int, int]] = []
    segment_start = 0
    index = 0
    line_starts = [0]
    line_starts.extend(match.end() for match in re.finditer("\n", source))
    while index < len(source):
        if index % 4096 == 0:
            builder.check_deadline()
        char = source[index]
        if char == "/" and index + 1 < len(source) and source[index + 1] == "*":
            end = source.find("*/", index + 2)
            if end < 0:
                return rules, "unterminated_comment"
            index = end + 2
            continue
        if char in {"'", '"'}:
            quote = char
            index += 1
            while index < len(source):
                if source[index] == "\\":
                    index += 2
                    continue
                if source[index] == quote:
                    index += 1
                    break
                index += 1
            else:
                return rules, "unterminated_string"
            continue
        if char == "{":
            header = source[segment_start:index].strip()
            stack.append((header, index + 1, segment_start))
            segment_start = index + 1
        elif char == "}":
            if not stack:
                return rules, "unmatched_closing_brace"
            header, body_start, header_offset = stack.pop()
            rules.append(
                _CssRule(header=header, body=source[body_start:index], offset=header_offset)
            )
            segment_start = index + 1
        elif char == ";" and not stack:
            segment_start = index + 1
        index += 1
    if stack:
        return rules, "unclosed_block"
    return rules, None


def _css_declarations(body: str) -> list[tuple[str, str]]:
    segments: list[str] = []
    start = 0
    quote: str | None = None
    escaped = False
    paren_depth = 0
    index = 0
    while index < len(body):
        char = body[index]
        if char == "/" and index + 1 < len(body) and body[index + 1] == "*":
            end = body.find("*/", index + 2)
            if end < 0:
                break
            index = end + 2
            continue
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth = max(0, paren_depth - 1)
        elif char == ";" and paren_depth == 0:
            segments.append(body[start:index])
            start = index + 1
        index += 1
    segments.append(body[start:])
    declarations: list[tuple[str, str]] = []
    for segment in segments:
        quote = None
        paren_depth = 0
        colon = -1
        for index, char in enumerate(segment):
            if quote is not None:
                if char == quote and (index == 0 or segment[index - 1] != "\\"):
                    quote = None
            elif char in {"'", '"'}:
                quote = char
            elif char == "(":
                paren_depth += 1
            elif char == ")":
                paren_depth = max(0, paren_depth - 1)
            elif char == ":" and paren_depth == 0:
                colon = index
                break
        if colon < 0:
            continue
        name = segment[:colon].strip().casefold()
        value = " ".join(segment[colon + 1 :].split())
        if name and value:
            declarations.append((name, value))
    return declarations


def _emit_inline_style_evidence(
    style: str,
    entry: ReconstructionInventoryEntry,
    builder: _EvidenceBuilder,
    *,
    tag: str,
    line: int,
    column: int,
) -> None:
    for property_name, property_value in _css_declarations(style):
        if property_name not in _LAYOUT_STYLE_PROPERTIES:
            continue
        if "url(" in property_value.casefold() or "expression(" in property_value.casefold():
            property_value = "[active value omitted]"
        property_value = _normalized_text(property_value, limit=120)
        builder.add(
            entry,
            kind="inline_style_signal",
            claim=f"Observed inline CSS {property_name}: {property_value}",
            evidence_basis="The style attribute is directly present in inspected HTML.",
            line=line,
            column=column,
            details={"element": tag, "property": property_name, "value": property_value},
        )


def _strip_css_comments(value: str) -> str:
    result: list[str] = []
    index = 0
    quote: str | None = None
    while index < len(value):
        char = value[index]
        if quote is not None:
            result.append(char)
            if char == "\\" and index + 1 < len(value):
                index += 1
                result.append(value[index])
            elif char == quote:
                quote = None
        elif char in {"'", '"'}:
            quote = char
            result.append(char)
        elif char == "/" and index + 1 < len(value) and value[index + 1] == "*":
            end = value.find("*/", index + 2)
            if end < 0:
                break
            result.append(" ")
            index = end + 1
        else:
            result.append(char)
        index += 1
    return "".join(result)


def _emit_css_evidence(
    source: str,
    entry: ReconstructionInventoryEntry,
    builder: _EvidenceBuilder,
    *,
    line_offset: int = 0,
    first_line_column_offset: int = 0,
) -> str | None:
    rules, parse_issue = _css_rules(source, builder)
    line_starts = [0]
    line_starts.extend(match.end() for match in re.finditer("\n", source))
    for rule in rules:
        builder.check_deadline()
        header = _strip_css_comments(rule.header).strip()
        if not header:
            continue
        line, column = _line_column(source, line_starts, rule.offset)
        line += line_offset
        if line == line_offset + 1:
            column += first_line_column_offset
        if header.startswith("@"):
            at_rule = header.split(maxsplit=1)[0].casefold()
            if at_rule in {"@container", "@font-face", "@keyframes", "@media", "@supports"}:
                builder.add(
                    entry,
                    kind="css_at_rule",
                    claim=f"Observed CSS {at_rule} rule.",
                    evidence_basis="The at-rule is present in the inspected stylesheet source.",
                    line=line,
                    column=column,
                    details={"at_rule": at_rule},
                )
        else:
            selector = _normalized_text(header)
            builder.add(
                entry,
                kind="css_selector",
                claim=f"Observed CSS selector: {selector}",
                evidence_basis="The selector is directly present in the inspected stylesheet.",
                line=line,
                column=column,
                details={"selector": selector},
            )
        for property_name, property_value in _css_declarations(_strip_css_comments(rule.body)):
            if property_name not in _LAYOUT_STYLE_PROPERTIES:
                continue
            if "url(" in property_value.casefold() or "expression(" in property_value.casefold():
                property_value = "[active value omitted]"
            property_value = _normalized_text(property_value, limit=120)
            builder.add(
                entry,
                kind="css_style_signal",
                claim=f"Observed CSS {property_name}: {property_value}",
                evidence_basis="The declaration is directly present in the inspected stylesheet.",
                line=line,
                column=column,
                details={
                    "selector": _normalized_text(header, limit=120),
                    "property": property_name,
                    "value": property_value,
                },
            )
    return parse_issue


def _advance_position(source: str, start: int, end: int, line: int, column: int) -> tuple[int, int]:
    segment = source[start:end]
    newlines = segment.count("\n")
    if newlines:
        return line + newlines, len(segment.rsplit("\n", maxsplit=1)[-1]) + 1
    return line, column + len(segment)


def _lex_javascript(
    source: str,
    builder: _EvidenceBuilder,
    *,
    line_offset: int = 0,
    first_line_column_offset: int = 0,
    max_tokens: int = _MAX_JS_TOKENS_PER_FILE,
) -> tuple[list[_Token], str | None]:
    tokens: list[_Token] = []
    index = 0
    line = line_offset + 1
    column = first_line_column_offset + 1
    previous_value: str | None = None
    regex_prefix_values = {
        "(",
        ")",
        "[",
        "{",
        "}",
        "=",
        ":",
        ",",
        ";",
        "!",
        "?",
        "return",
        "=>",
    }

    def advance(end: int) -> None:
        nonlocal index, line, column
        line, column = _advance_position(source, index, end, line, column)
        index = end

    def append_token(kind: str, value: str, start: int, start_line: int, start_column: int) -> None:
        nonlocal previous_value
        if len(tokens) >= max_tokens:
            raise OverflowError("token_limit")
        tokens.append(_Token(kind, value, start_line, start_column, start))
        previous_value = value

    try:
        while index < len(source):
            if index % 4096 == 0:
                builder.check_deadline()
            char = source[index]
            if char.isspace():
                end = index + 1
                while end < len(source) and source[end].isspace():
                    end += 1
                advance(end)
                continue
            start = index
            start_line, start_column = line, column
            if char == "/" and source[index : index + 2] == "//":
                end = source.find("\n", index + 2)
                advance(len(source) if end < 0 else end)
                continue
            if char == "/" and source[index : index + 2] == "/*":
                end = source.find("*/", index + 2)
                if end < 0:
                    return tokens, "unterminated_comment"
                advance(end + 2)
                continue
            if char in {"'", '"', "`"}:
                quote = char
                end = index + 1
                escaped = False
                dynamic_template = False
                while end < len(source):
                    current = source[end]
                    if escaped:
                        escaped = False
                    elif current == "\\":
                        escaped = True
                    elif quote == "`" and source.startswith("${", end):
                        dynamic_template = True
                    elif current == quote:
                        break
                    elif quote != "`" and current in "\r\n":
                        return tokens, "unterminated_string"
                    end += 1
                if end >= len(source):
                    return (
                        tokens,
                        "unterminated_template" if quote == "`" else "unterminated_string",
                    )
                raw_value = source[index + 1 : end]
                value = raw_value.replace("\\/", "/")
                advance(end + 1)
                append_token(
                    "dynamic_template" if dynamic_template else "string",
                    value,
                    start,
                    start_line,
                    start_column,
                )
                if dynamic_template:
                    return tokens, "template_interpolation_unsupported"
                continue
            if char == "/" and (previous_value is None or previous_value in regex_prefix_values):
                end = index + 1
                escaped = False
                in_character_class = False
                closed = False
                while end < len(source):
                    current = source[end]
                    if current in "\r\n":
                        break
                    if escaped:
                        escaped = False
                    elif current == "\\":
                        escaped = True
                    elif current == "[":
                        in_character_class = True
                    elif current == "]":
                        in_character_class = False
                    elif current == "/" and not in_character_class:
                        end += 1
                        while end < len(source) and source[end].isalpha():
                            end += 1
                        closed = True
                        break
                    end += 1
                if not closed:
                    return tokens, "unsupported_regular_expression"
                advance(end)
                append_token("regex", "", start, start_line, start_column)
                if index != start:
                    continue
            if char.isalpha() or char in {"_", "$"} or ord(char) > 127:
                end = index + 1
                while end < len(source):
                    current = source[end]
                    if not (current.isalnum() or current in {"_", "$"} or ord(current) > 127):
                        break
                    end += 1
                value = source[index:end]
                advance(end)
                append_token("identifier", value, start, start_line, start_column)
                continue
            if char.isdigit():
                end = index + 1
                while end < len(source) and (source[end].isalnum() or source[end] in {".", "_"}):
                    end += 1
                value = source[index:end]
                advance(end)
                append_token("number", value, start, start_line, start_column)
                continue
            value = source[index : index + 2] if source[index : index + 2] in {"=>", "?."} else char
            advance(index + len(value))
            append_token("punctuation", value, start, start_line, start_column)
        return tokens, None
    except OverflowError as error:
        return tokens, str(error)


def _module_status(
    specifier: str,
    source_path: str,
    source_root: str,
    known_paths: dict[str, str],
) -> tuple[str, str | None, str]:
    safe_specifier = _safe_display(specifier)
    if not specifier.startswith((".", "/")):
        return "external_package", None, safe_specifier
    status, target = _resolve_local_reference(source_path, source_root, specifier, known_paths)
    if status in {"unsafe", "external"} or target is None:
        return status, target, safe_specifier
    candidates = [target]
    if not PurePosixPath(target).suffix:
        candidates.extend(
            f"{target}{suffix}"
            for suffix in (".js", ".jsx", ".mjs", ".ts", ".tsx", ".json", ".css")
        )
        candidates.extend(
            f"{target}/index{suffix}" for suffix in (".js", ".jsx", ".mjs", ".ts", ".tsx", ".json")
        )
    resolved = next(
        (
            known_paths[candidate.casefold()]
            for candidate in candidates
            if candidate.casefold() in known_paths
        ),
        None,
    )
    return (
        ("resolved", resolved, safe_specifier)
        if resolved
        else ("unresolved", target, safe_specifier)
    )


def _import_specifiers(tokens: list[_Token]) -> list[tuple[_Token, str]]:
    imports: list[tuple[_Token, str]] = []
    for index, token in enumerate(tokens):
        if token.kind != "identifier" or token.value not in {"import", "export", "require"}:
            continue
        if token.value == "require":
            if (
                index + 2 < len(tokens)
                and tokens[index + 1].value == "("
                and tokens[index + 2].kind == "string"
            ):
                imports.append((tokens[index + 2], tokens[index + 2].value))
            continue
        if index + 1 < len(tokens) and tokens[index + 1].kind == "string":
            imports.append((tokens[index + 1], tokens[index + 1].value))
            continue
        if (
            token.value == "import"
            and index + 2 < len(tokens)
            and tokens[index + 1].value == "("
            and tokens[index + 2].kind == "string"
        ):
            imports.append((tokens[index + 2], tokens[index + 2].value))
            continue
        for cursor in range(index + 1, min(index + 80, len(tokens))):
            if tokens[cursor].value in {";", "import", "export"}:
                break
            if tokens[cursor].value == "from" and cursor + 1 < len(tokens):
                if tokens[cursor + 1].kind == "string":
                    imports.append((tokens[cursor + 1], tokens[cursor + 1].value))
                break
    return imports


def _emit_javascript_evidence(
    source: str,
    text_file: ReconstructionInventoryTextFile,
    entry: ReconstructionInventoryEntry,
    builder: _EvidenceBuilder,
    known_paths: dict[str, str],
    *,
    line_offset: int = 0,
    first_line_column_offset: int = 0,
    max_tokens: int = _MAX_JS_TOKENS_PER_FILE,
) -> tuple[str | None, bool, int]:
    tokens, parse_issue = _lex_javascript(
        source,
        builder,
        line_offset=line_offset,
        first_line_column_offset=first_line_column_offset,
        max_tokens=max_tokens,
    )
    dynamic_behavior = False
    for specifier_token, specifier in _import_specifiers(tokens):
        status, target, display = _module_status(
            specifier,
            text_file.logical_path,
            text_file.source_root,
            known_paths,
        )
        details: dict[str, object] = {"specifier": display, "status": status}
        if target is not None:
            details["target_path"] = target
        builder.add(
            entry,
            kind="module_import",
            claim="Observed a JavaScript/TypeScript module import declaration.",
            evidence_basis="The import specifier is present; the module was not loaded.",
            line=specifier_token.line,
            column=specifier_token.column,
            details=details,
        )

    tag_names = {"a", "button", "form", "input", "select", "textarea"}
    navigation_calls = {"navigate", "redirect", "pushState", "replaceState"}
    state_calls = {"useReducer", "useState", "setState"}
    api_calls = {"fetch", "WebSocket", "XMLHttpRequest"}
    for index, token in enumerate(tokens):
        if index % 512 == 0:
            builder.check_deadline()
        next_token = tokens[index + 1] if index + 1 < len(tokens) else None
        previous_token = tokens[index - 1] if index else None
        if (
            token.kind == "identifier"
            and token.value in tag_names
            and previous_token is not None
            and previous_token.value == "<"
            and next_token is not None
            and (
                next_token.value == ">"
                or next_token.value.casefold() in _JSX_EVENT_PROPERTIES
                or next_token.value in _JSX_ATTRIBUTE_NAMES
            )
        ):
            builder.add(
                entry,
                kind="jsx_element",
                claim=f"Observed a JSX <{token.value}> element.",
                evidence_basis="The JSX-like element is present in source; it was not rendered.",
                line=token.line,
                column=token.column,
                details={"tag": token.value},
            )
        if (
            token.kind == "identifier"
            and token.value.casefold() in _JSX_EVENT_PROPERTIES
            and next_token is not None
            and next_token.value == "="
        ):
            builder.add(
                entry,
                kind="event_binding",
                claim=f"Observed a source-level {token.value} event binding.",
                evidence_basis="The event-like property is present; its handler was not invoked.",
                line=token.line,
                column=token.column,
                details={"event_property": token.value},
            )
        if token.value == "addEventListener" and next_token is not None and next_token.value == "(":
            event_token = tokens[index + 2] if index + 2 < len(tokens) else None
            if event_token is not None and event_token.kind == "string":
                builder.add(
                    entry,
                    kind="event_binding",
                    claim="Observed an addEventListener event binding.",
                    evidence_basis="Listener declaration is present; it was not invoked.",
                    line=token.line,
                    column=token.column,
                    details={"event_name": _normalized_text(event_token.value, limit=64)},
                )
        if token.value in state_calls and next_token is not None and next_token.value == "(":
            builder.add(
                entry,
                kind="state_signal",
                claim=f"Observed a source-level {token.value} state/update call.",
                evidence_basis="The call is present; state changes were not verified.",
                line=token.line,
                column=token.column,
                details={"signal": token.value},
            )
        if token.value in navigation_calls and next_token is not None and next_token.value == "(":
            target_token = tokens[index + 2] if index + 2 < len(tokens) else None
            if target_token is not None and target_token.kind == "string":
                status, target = _resolve_local_reference(
                    text_file.logical_path,
                    text_file.source_root,
                    target_token.value,
                    known_paths,
                )
                details = {
                    "signal": token.value,
                    "target": _safe_display(target_token.value),
                    "status": status,
                }
                if target is not None:
                    details["target_path"] = target
                builder.add(
                    entry,
                    kind="navigation_signal",
                    claim="Observed a source-level navigation call with a literal target.",
                    evidence_basis="The call and target are present; navigation was not performed.",
                    line=token.line,
                    column=token.column,
                    details=details,
                )
        if (
            token.kind == "identifier"
            and token.value in {"path", "to", "href"}
            and next_token is not None
            and next_token.value in {"=", ":"}
            and index + 2 < len(tokens)
            and tokens[index + 2].kind == "string"
        ):
            value_token = tokens[index + 2]
            status, target = _resolve_local_reference(
                text_file.logical_path,
                text_file.source_root,
                value_token.value,
                known_paths,
            )
            details = {
                "field": token.value,
                "target": _safe_display(value_token.value),
                "status": status,
            }
            if target is not None:
                details["target_path"] = target
            builder.add(
                entry,
                kind="literal_navigation_property",
                claim=f"Observed a literal source property named {token.value}.",
                evidence_basis="The property and value are present; route meaning is unverified.",
                line=token.line,
                column=token.column,
                details=details,
            )
        if token.value in api_calls and next_token is not None and next_token.value == "(":
            url_token = tokens[index + 2] if index + 2 < len(tokens) else None
            api_details: dict[str, object] = {"client_signal": token.value}
            if url_token is not None and url_token.kind == "string":
                api_details["target"] = _safe_display(url_token.value)
            builder.add(
                entry,
                kind="service_integration_signal",
                claim="Observed a source-level network/service client call.",
                evidence_basis="The client call is present; no endpoint was contacted.",
                line=token.line,
                column=token.column,
                details=api_details,
            )
        if (
            token.kind == "identifier"
            and token.value in {"eval", "Function"}
            and next_token is not None
            and next_token.value == "("
        ):
            dynamic_behavior = True
            builder.add(
                entry,
                kind="dynamic_code_limitation",
                claim="Dynamic code construction is present and was not evaluated.",
                classification="unknown",
                evidence_basis="Dynamic evaluation appears; its result is unknown.",
                line=token.line,
                column=token.column,
                details={"signal": token.value},
            )
        if token.kind == "dynamic_template":
            dynamic_behavior = True
            builder.add(
                entry,
                kind="dynamic_value_limitation",
                claim="A template literal contains interpolation whose runtime value is unknown.",
                classification="unknown",
                evidence_basis="Template interpolation is present; its value was not evaluated.",
                line=token.line,
                column=token.column,
            )
        if (
            token.value in {"process", "import"}
            and next_token is not None
            and next_token.value == "."
        ):
            following = tokens[index + 2] if index + 2 < len(tokens) else None
            if following is not None and following.value in {"env", "meta"}:
                dynamic_behavior = True
                builder.add(
                    entry,
                    kind="environment_dependency_limitation",
                    claim="Environment-dependent values cannot be resolved by static inspection.",
                    classification="unknown",
                    evidence_basis="Environment access is present; deployment values are unknown.",
                    line=token.line,
                    column=token.column,
                    details={"signal": f"{token.value}.{following.value}"},
                )

    builder.add(
        entry,
        kind="runtime_behavior_unknown",
        claim="Runtime-generated behavior and backend outcomes remain unconfirmed.",
        classification="unknown",
        evidence_basis="Only lexical signals were inspected; code and endpoints were not executed.",
        line=line_offset + 1,
        column=first_line_column_offset + 1,
        details={"analysis_boundary": "non_executing_static_analysis"},
    )
    return parse_issue, dynamic_behavior, len(tokens)


def _make_unknown(
    builder: _EvidenceBuilder,
    entry: ReconstructionInventoryEntry,
    *,
    code: str,
    reason: str,
    line: int = 1,
    column: int = 1,
) -> None:
    builder.add(
        entry,
        kind="analysis_limitation",
        claim=reason,
        classification="unknown",
        evidence_basis="The bounded source analyzer could not establish this behavior.",
        confidence="unavailable",
        coverage="unavailable",
        line=line,
        column=column,
        details={"limitation_code": code},
    )


def _coverage_label(
    *,
    eligible_files: int,
    inspected_files: int,
    unavailable_files: int,
    unsupported_files: int,
    parse_errors: int,
    evidence_limit_reached: bool,
) -> str:
    if eligible_files == 0:
        return "unavailable"
    if (
        inspected_files == eligible_files
        and unavailable_files == 0
        and unsupported_files == 0
        and parse_errors == 0
        and not evidence_limit_reached
    ):
        return "high"
    if inspected_files * 2 >= eligible_files and inspected_files > 0:
        return "medium"
    return "low"


def _evidence_sort_key(item: dict[str, object]) -> tuple[str, int, int, str, str]:
    provenance = cast(dict[str, object], item["provenance"])
    locator = cast(dict[str, int], provenance["locator"])
    return (
        str(provenance["logical_path"]).casefold(),
        locator["line"],
        locator["column"],
        str(item["kind"]),
        str(item["evidence_id"]),
    )


def build_reconstruction_behavior_evidence(
    inventory: ReconstructionInventoryResult,
    source_report: dict[str, object],
    *,
    max_evidence: int = 5000,
    timeout_seconds: float = 300.0,
) -> dict[str, object]:
    """Return a complete M12.3 report snapshot with additive behavior/UI evidence."""

    if source_report.get("manifest_sha256") != inventory.manifest_sha256:
        raise ReconstructionBehaviorAnalysisError(
            "The source report and captured behavior evidence have different manifest hashes."
        )
    if timeout_seconds <= 0:
        raise ValueError("Behavior/UI analysis timeout must be positive.")
    deadline = time.monotonic() + timeout_seconds
    builder = _EvidenceBuilder(max_evidence=max_evidence, deadline_monotonic=deadline)
    entries_by_path = {entry.logical_path.casefold(): entry for entry in inventory.entries}
    text_by_path = {
        text_file.logical_path.casefold(): text_file for text_file in inventory.text_files
    }
    eligible_entries = [
        entry
        for entry in inventory.entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in _SUPPORTED_SUFFIXES
    ]
    unsupported_entries = [
        entry
        for entry in inventory.entries
        if PurePosixPath(entry.logical_path).suffix.casefold() in _UNSUPPORTED_FRAMEWORK_SUFFIXES
    ]
    inspected_files = 0
    unavailable_files = 0
    parse_errors = 0
    limitations: list[dict[str, object]] = []
    known_paths = {path: entry.logical_path for path, entry in entries_by_path.items()}

    for entry in unsupported_entries:
        builder.check_deadline()
        unavailable_files += 1
        limitations.append(
            {
                "code": "FRAMEWORK_SOURCE_UNSUPPORTED",
                "source_path": entry.source_path,
                "path": entry.logical_path,
            }
        )
        _make_unknown(
            builder,
            entry,
            code="FRAMEWORK_SOURCE_UNSUPPORTED",
            reason="Embedded framework source syntax is not parsed by this analyzer.",
        )

    for entry in eligible_entries:
        builder.check_deadline()
        text_file = text_by_path.get(entry.logical_path.casefold())
        if text_file is None:
            unavailable_files += 1
            limitations.append(
                {
                    "code": "SOURCE_TEXT_UNAVAILABLE",
                    "source_path": entry.source_path,
                    "path": entry.logical_path,
                }
            )
            _make_unknown(
                builder,
                entry,
                code="SOURCE_TEXT_UNAVAILABLE",
                reason="Eligible source text was not captured within the inventory bounds.",
            )
            continue
        if text_file.content is None:
            unavailable_files += 1
            code = text_file.limitation or "source_text_unavailable"
            limitations.append(
                {"code": code.upper(), "source_path": entry.source_path, "path": entry.logical_path}
            )
            _make_unknown(
                builder,
                entry,
                code=code.upper(),
                reason="Source text was omitted by a configured file or aggregate capture limit.",
            )
            continue
        try:
            source = text_file.content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            unavailable_files += 1
            limitations.append(
                {
                    "code": "SOURCE_TEXT_ENCODING_UNSUPPORTED",
                    "source_path": entry.source_path,
                    "path": entry.logical_path,
                }
            )
            _make_unknown(
                builder,
                entry,
                code="SOURCE_TEXT_ENCODING_UNSUPPORTED",
                reason="Source text is not valid UTF-8 and was not decoded for analysis.",
            )
            continue

        suffix = PurePosixPath(entry.logical_path).suffix.casefold()
        if suffix in {".htm", ".html"}:
            parser = _HTMLBehaviorParser(
                builder=builder,
                entry=entry,
                source_root=text_file.source_root,
                known_paths=known_paths,
            )
            try:
                parser.feed(source)
                parser.close()
            except (AssertionError, ValueError):
                parse_errors += 1
                limitations.append(
                    {
                        "code": "HTML_SOURCE_MALFORMED",
                        "source_path": entry.source_path,
                        "path": entry.logical_path,
                    }
                )
                _make_unknown(
                    builder,
                    entry,
                    code="HTML_SOURCE_MALFORMED",
                    reason="HTML parsing stopped; earlier findings may be incomplete.",
                )
            if parser.unsupported:
                parse_errors += 1
                limitations.append(
                    {
                        "code": "HTML_CAPTURE_DEPTH_LIMIT",
                        "source_path": entry.source_path,
                        "path": entry.logical_path,
                    }
                )
                _make_unknown(
                    builder,
                    entry,
                    code="HTML_CAPTURE_DEPTH_LIMIT",
                    reason="Nested visible-text capture exceeded the bounded parser depth.",
                )
            for style_issue in parser.style_parse_issues:
                parse_errors += 1
                limitations.append(
                    {
                        "code": "EMBEDDED_CSS_SOURCE_UNSUPPORTED",
                        "source_path": entry.source_path,
                        "path": entry.logical_path,
                        "reason": style_issue,
                    }
                )
                _make_unknown(
                    builder,
                    entry,
                    code="EMBEDDED_CSS_SOURCE_UNSUPPORTED",
                    reason="An embedded stylesheet contains malformed or unsupported syntax.",
                )
            inline_tokens_used = 0
            for script in parser.script_captures:
                if script.capture_limit_code in {
                    "INLINE_SCRIPT_COUNT_LIMIT",
                    "INLINE_SCRIPT_TOTAL_CAPTURE_LIMIT",
                    "INLINE_SCRIPT_TYPE_UNSUPPORTED",
                }:
                    script_issue = script.capture_limit_code
                    parse_errors += 1
                    limitations.append(
                        {
                            "code": script_issue,
                            "source_path": entry.source_path,
                            "path": entry.logical_path,
                            "line": script.line,
                            "column": script.column,
                        }
                    )
                    reason = (
                        "An inline script uses a type that is not supported as JavaScript."
                        if script_issue == "INLINE_SCRIPT_TYPE_UNSUPPORTED"
                        else "Inline script capture exceeded a configured per-file bound."
                    )
                    _make_unknown(
                        builder,
                        entry,
                        code=script_issue,
                        reason=reason,
                        line=script.line,
                        column=script.column,
                    )
                    continue

                remaining_tokens = max(0, _MAX_JS_TOKENS_PER_FILE - inline_tokens_used)
                parse_issue, _dynamic, token_count = _emit_javascript_evidence(
                    script.text,
                    text_file,
                    entry,
                    builder,
                    known_paths,
                    line_offset=(script.data_line or script.line) - 1,
                    first_line_column_offset=(script.data_column or script.column) - 1,
                    max_tokens=remaining_tokens,
                )
                inline_tokens_used += token_count
                if script.capture_limit_code == "INLINE_SCRIPT_CONTENT_LIMIT":
                    parse_errors += 1
                    limitations.append(
                        {
                            "code": script.capture_limit_code,
                            "source_path": entry.source_path,
                            "path": entry.logical_path,
                            "line": script.line,
                            "column": script.column,
                        }
                    )
                    _make_unknown(
                        builder,
                        entry,
                        code=script.capture_limit_code,
                        reason=(
                            "Inline JavaScript exceeded its bounded capture size; "
                            "the captured prefix alone was analyzed."
                        ),
                        line=script.line,
                        column=script.column,
                    )
                if parse_issue is not None and not script.truncated:
                    parse_errors += 1
                    issue_code = (
                        "INLINE_SCRIPT_TOKEN_LIMIT"
                        if parse_issue == "token_limit"
                        else "INLINE_SCRIPT_SOURCE_UNSUPPORTED"
                    )
                    limitations.append(
                        {
                            "code": issue_code,
                            "source_path": entry.source_path,
                            "path": entry.logical_path,
                            "line": script.line,
                            "column": script.column,
                            "reason": parse_issue,
                        }
                    )
                    _make_unknown(
                        builder,
                        entry,
                        code=issue_code,
                        reason=(
                            "Inline JavaScript analysis stopped at an unsupported syntax "
                            "or token bound."
                        ),
                        line=script.line,
                        column=script.column,
                    )
            if parser.forms and parser.form_control_ids:
                form_ids = tuple(item for item in parser.forms if item)
                control_ids = tuple(item for item in parser.form_control_ids if item)
                if form_ids and control_ids:
                    builder.add(
                        entry,
                        kind="form_flow_inference",
                        claim="Forms and controls likely form a user input flow.",
                        classification="inferred",
                        evidence_basis="Form and interactive controls co-occur in inspected HTML.",
                        line=1,
                        column=1,
                        supports=tuple(sorted(set(form_ids + control_ids))),
                    )
        elif suffix == ".css":
            parse_issue = _emit_css_evidence(source, entry, builder)
            if parse_issue is not None:
                parse_errors += 1
                limitations.append(
                    {
                        "code": "CSS_SOURCE_UNSUPPORTED",
                        "source_path": entry.source_path,
                        "path": entry.logical_path,
                        "reason": parse_issue,
                    }
                )
                _make_unknown(
                    builder,
                    entry,
                    code="CSS_SOURCE_UNSUPPORTED",
                    reason="CSS parsing stopped at unsupported syntax; runtime remains unknown.",
                )
        else:
            parse_issue, _dynamic, _token_count = _emit_javascript_evidence(
                source,
                text_file,
                entry,
                builder,
                known_paths,
            )
            if parse_issue is not None:
                parse_errors += 1
                limitations.append(
                    {
                        "code": "JAVASCRIPT_SOURCE_UNSUPPORTED",
                        "source_path": entry.source_path,
                        "path": entry.logical_path,
                        "reason": parse_issue,
                    }
                )
                _make_unknown(
                    builder,
                    entry,
                    code="JAVASCRIPT_SOURCE_UNSUPPORTED",
                    reason="JavaScript/TypeScript lexical analysis stopped at unsupported syntax.",
                )
        inspected_files += 1
        if builder.limit_reached:
            limitations.append({"code": "BEHAVIOR_EVIDENCE_COUNT_LIMIT"})
            break

    limitations.sort(
        key=lambda item: (
            str(item.get("source_path", "")).casefold(),
            str(item.get("path", "")).casefold(),
            str(item["code"]),
            str(item.get("reason", "")),
        )
    )
    evidence = sorted(builder.items, key=_evidence_sort_key)
    behavior_payload: dict[str, object] = {
        "schema_version": _EVIDENCE_SCHEMA_VERSION,
        "analyzer_version": _ANALYZER_VERSION,
        "source_manifest_sha256": inventory.manifest_sha256,
        "evidence": evidence,
        "limitations": limitations,
        "coverage": {
            "eligible_file_count": len(eligible_entries),
            "inspected_file_count": inspected_files,
            "unavailable_file_count": unavailable_files,
            "unsupported_file_count": len(unsupported_entries),
            "parse_error_count": parse_errors,
            "label": _coverage_label(
                eligible_files=len(eligible_entries),
                inspected_files=inspected_files,
                unavailable_files=unavailable_files,
                unsupported_files=len(unsupported_entries),
                parse_errors=parse_errors,
                evidence_limit_reached=builder.limit_reached,
            ),
            "rubric_version": 1,
        },
    }
    complete_snapshot = dict(source_report)
    complete_snapshot["behavior_ui"] = behavior_payload
    return complete_snapshot
