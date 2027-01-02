"""Turn one source HTML page into a typed React module.

React renders the page's markup. Attributes that React does not type are set natively when the
element mounts, and the page's own scripts run unmodified, in order, after that. A page whose
behavior depends on how a browser parses the original document cannot be rebuilt this way. It stays
in an inert frame, with the reason recorded.

Nothing here runs source code: this module only reads and writes text.
"""

from __future__ import annotations

import hashlib
import html
import json
import posixpath
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from backend.app.services.reconstruction_planning import (
    ReconstructionPlanningError,
    normalize_output_path,
)

MAX_MARKUP_DEPTH = 200


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


VOID_TAGS = _words("area base br col embed hr img input link meta param source track wbr")
# Elements that @types/react declares. Any other element is created by name instead.
_TYPED_TAGS = _words(
    "a abbr address area article aside audio b bdi bdo big blockquote br button canvas caption "
    "cite code col colgroup data datalist dd del details dfn dialog div dl dt em embed "
    "fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr i iframe img "
    "input ins kbd label legend li link main map mark menu menuitem meter nav object ol "
    "optgroup option output p param picture pre progress q rp rt ruby s samp section select "
    "small source span strong style sub summary sup table tbody td textarea tfoot th thead "
    "time tr track u ul var video wbr "
    "svg circle clipPath defs desc ellipse filter foreignObject g image line linearGradient "
    "marker mask metadata path pattern polygon polyline radialGradient rect stop symbol text "
    "textPath tspan use view"
)
_SVG_TAG_CASE = {
    name.casefold(): name
    for name in _words(
        "altGlyph altGlyphDef altGlyphItem animateColor animateMotion animateTransform clipPath "
        "feBlend feColorMatrix feComponentTransfer feComposite feConvolveMatrix feDiffuseLighting "
        "feDisplacementMap feDistantLight feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR "
        "feGaussianBlur feImage feMerge feMergeNode feMorphology feOffset fePointLight "
        "feSpecularLighting feSpotLight feTile feTurbulence foreignObject glyphRef linearGradient "
        "radialGradient textPath"
    )
}
_SVG_ATTRIBUTE_CASE = {
    name.casefold(): name
    for name in _words(
        "attributeName attributeType baseFrequency baseProfile calcMode clipPathUnits "
        "diffuseConstant edgeMode filterUnits glyphRef gradientTransform gradientUnits "
        "kernelMatrix kernelUnitLength keyPoints keySplines keyTimes lengthAdjust "
        "limitingConeAngle markerHeight markerUnits markerWidth maskContentUnits maskUnits "
        "numOctaves pathLength patternContentUnits patternTransform patternUnits pointsAtX "
        "pointsAtY pointsAtZ preserveAlpha preserveAspectRatio primitiveUnits refX refY "
        "repeatCount repeatDur requiredExtensions requiredFeatures specularConstant "
        "specularExponent spreadMethod startOffset stdDeviation stitchTiles surfaceScale "
        "systemLanguage tableValues targetX targetY textLength viewBox viewTarget "
        "xChannelSelector yChannelSelector zoomAndPan"
    )
}

_SIZED_TAGS = _words("img canvas video iframe svg rect image")
# Attributes written as JSX. Everything else is set natively, exactly as the source spells it.
_STRING_ATTRIBUTES: dict[str, tuple[str, frozenset[str] | None]] = {
    "class": ("className", None),
    "id": ("id", None),
    "title": ("title", None),
    "lang": ("lang", None),
    "href": ("href", frozenset({"a", "area", "link"})),
    "rel": ("rel", frozenset({"a", "area", "link"})),
    "src": ("src", frozenset({"img", "iframe", "audio", "video", "source", "track", "embed"})),
    "sandbox": ("sandbox", frozenset({"iframe"})),
    "alt": ("alt", frozenset({"img", "area"})),
    "poster": ("poster", frozenset({"video"})),
    "for": ("htmlFor", frozenset({"label", "output"})),
    "name": ("name", _words("button fieldset form input output select textarea")),
    "placeholder": ("placeholder", frozenset({"input", "textarea"})),
    "width": ("width", _SIZED_TAGS),
    "height": ("height", _SIZED_TAGS),
    "media": ("media", frozenset({"link", "style", "source"})),
}
_SVG_STRING_ATTRIBUTES = _words(
    "viewBox d cx cy r rx ry x y x1 y1 x2 y2 points fill stroke transform"
)
_NUMBER_ATTRIBUTES: dict[str, tuple[str, frozenset[str] | None]] = {
    "tabindex": ("tabIndex", None),
    "colspan": ("colSpan", frozenset({"td", "th"})),
    "rowspan": ("rowSpan", frozenset({"td", "th"})),
    "rows": ("rows", frozenset({"textarea"})),
    "cols": ("cols", frozenset({"textarea"})),
    "maxlength": ("maxLength", frozenset({"input", "textarea"})),
    "minlength": ("minLength", frozenset({"input", "textarea"})),
    "start": ("start", frozenset({"ol"})),
}
_BOOLEAN_ATTRIBUTES: dict[str, tuple[str, frozenset[str]]] = {
    "autofocus": ("autoFocus", _words("button input select textarea")),
    "checked": ("defaultChecked", frozenset({"input"})),
    "controls": ("controls", frozenset({"audio", "video"})),
    "autoplay": ("autoPlay", frozenset({"audio", "video"})),
    "loop": ("loop", frozenset({"audio", "video"})),
    "muted": ("muted", frozenset({"audio", "video"})),
    "playsinline": ("playsInline", frozenset({"video"})),
    "disabled": ("disabled", _words("button fieldset input optgroup option select")),
    "multiple": ("multiple", frozenset({"input", "select"})),
    "novalidate": ("noValidate", frozenset({"form"})),
    "open": ("open", frozenset({"details", "dialog"})),
    "readonly": ("readOnly", frozenset({"input", "textarea"})),
    "required": ("required", frozenset({"input", "select", "textarea"})),
}
_BUTTON_TYPES = frozenset({"button", "submit", "reset"})
# The value of these inputs is what they submit or show, and not something that a person edits.
_FIXED_VALUE_INPUTS = _words("button checkbox hidden radio reset submit")
_URL_ATTRIBUTES = frozenset({"href", "src", "poster", "data", "xlink:href"})
_TABLE_STRUCTURE_TAGS = frozenset({"table", "thead", "tbody", "tfoot", "tr", "colgroup"})
_TABLE_CONTENT_TAGS = _TABLE_STRUCTURE_TAGS | {
    "caption",
    "col",
    "td",
    "th",
    "script",
    "style",
    "template",
}
_CLASSIC_SCRIPT_TYPES = frozenset(
    {
        "",
        "text/javascript",
        "application/javascript",
        "text/ecmascript",
        "application/ecmascript",
        "application/x-javascript",
        "text/jscript",
    }
)

_BLOCK_TAGS = _words(
    "address article aside blockquote center details dialog dir div dl fieldset figcaption "
    "figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr main menu nav ol p pre search "
    "section table ul"
)
_ROW_GROUPS = frozenset({"thead", "tbody", "tfoot"})
_TABLE_PARTS = _ROW_GROUPS | {"td", "th", "tr", "caption", "colgroup"}
# An opening tag closes these open elements, looking no further than the listed containers.
_IMPLIED_END: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "li": (frozenset({"li"}), frozenset({"ul", "ol", "menu"})),
    "dt": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "dd": (frozenset({"dt", "dd"}), frozenset({"dl"})),
    "option": (frozenset({"option"}), frozenset({"select", "datalist", "optgroup"})),
    "optgroup": (frozenset({"option", "optgroup"}), frozenset({"select"})),
    "td": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    "th": (frozenset({"td", "th"}), frozenset({"tr", "table"})),
    "tr": (frozenset({"td", "th", "tr", "caption", "colgroup"}), frozenset({"table"})),
    "thead": (_TABLE_PARTS, frozenset({"table"})),
    "tbody": (_TABLE_PARTS, frozenset({"table"})),
    "tfoot": (_TABLE_PARTS, frozenset({"table"})),
    "rt": (frozenset({"rt", "rp"}), frozenset({"ruby"})),
    "rp": (frozenset({"rt", "rp"}), frozenset({"ruby"})),
}
_NOTHING_IMPLIED: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())
_OPTIONAL_END = _words("li dt dd p option optgroup td th tr thead tbody tfoot colgroup rt rp")
_ONLY_ONCE_OPEN = frozenset({"a", "button", "form"})
_UNSUPPORTED_TAGS = frozenset({"frameset", "frame", "noframes", "plaintext", "image", "isindex"})
_HEAD_TAGS = frozenset({"title", "meta", "link", "style", "script", "noscript"})

_ATTRIBUTE_NAME = re.compile(r"[A-Za-z_:][-A-Za-z0-9_:.]*")
_CSS_URL = re.compile(r"url\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^'\")\s]*))\s*\)", re.IGNORECASE)
_DOCUMENT_WRITE = re.compile(r"\bdocument\s*\.\s*(?:write|writeln|open)\s*\(")
_MODULE_IMPORT = re.compile(r"\bimport\s*[\w*{'\"(]|\bexport\b[^;]*\bfrom\b")
_BODY_CHILD_SELECTOR = re.compile(r"\bbody\s*>")

SourceFiles = Mapping[str, bytes]


class UnsupportedPage(Exception):
    """The page cannot be rebuilt from its markup, for the recorded reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class Node:
    tag: str
    attributes: dict[str, str | None]
    children: list[Node | str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """One page module, and the files and facts that go with it."""

    title: str
    component: bytes
    rendering: str
    reason: str | None = None
    scripts: dict[str, bytes] = field(default_factory=dict)
    limitations: frozenset[str] = frozenset()


def resolve_local_reference(source_path: str, reference: str) -> str | None:
    try:
        parsed = urlsplit(reference)
    except ValueError:
        return None
    if parsed.scheme or parsed.netloc or not parsed.path:
        return None
    # Inventory paths are in this form, and a browser sends the address as the page spells it.
    path = unicodedata.normalize("NFC", unquote(parsed.path))
    candidate = (
        path.lstrip("/")
        if path.startswith("/")
        else (PurePosixPath(source_path).parent / path).as_posix()
    )
    collapsed = posixpath.normpath(candidate)
    if collapsed in {".", ".."} or collapsed.startswith(("../", "/")):
        return None
    try:
        return normalize_output_path(collapsed)
    except ReconstructionPlanningError:
        return None


def page_address(source_path: str, route: str) -> str:
    """Return the address of a page. An index page is a directory, so relative addresses that its
    scripts build still resolve inside that directory."""

    is_index = PurePosixPath(source_path).stem.casefold() == "index"
    return f"{route}/" if is_index and route != "/" else route


def rewrite_local_reference(
    source_path: str,
    reference: str,
    published_urls: Mapping[str, str],
    route_by_source: Mapping[str, str],
) -> str:
    """Point a reference at the page route or published file that it names in the source."""

    target_path = resolve_local_reference(source_path, reference.strip())
    if target_path is None:
        return reference
    if target_path in route_by_source:
        replacement = page_address(target_path, route_by_source[target_path])
    elif target_path in published_urls:
        replacement = published_urls[target_path]
    else:
        return reference
    parsed = urlsplit(reference.strip())
    return urlunsplit(("", "", quote(replacement, safe="/-._~"), parsed.query, parsed.fragment))


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class _PageParser(HTMLParser):
    """Builds the element tree, refusing markup that a browser would rearrange."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("body", {})
        self.stack = [self.root]
        self.html_attributes: dict[str, str | None] = {}
        self.head: list[Node] = []
        self.has_doctype = False
        self._in_head = False

    def handle_decl(self, decl: str) -> None:
        if decl.strip().casefold() == "doctype html":
            self.has_doctype = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes: dict[str, str | None] = {}
        for name, value in attrs:
            attributes.setdefault(name, value)
        if tag == "base":
            raise UnsupportedPage("DOCUMENT_BASE")
        if tag == "html":
            self.html_attributes.update(attributes)
            return
        if tag == "head":
            self._in_head = True
            return
        if tag == "body":
            self._in_head = False
            self.root.attributes.update(attributes)
            return

        in_svg = any(node.tag == "svg" for node in self.stack)
        if in_svg or tag == "svg":
            attributes = {
                _SVG_ATTRIBUTE_CASE.get(name, name): value for name, value in attributes.items()
            }
        if in_svg:
            tag = _SVG_TAG_CASE.get(tag, tag)
        else:
            if tag in _UNSUPPORTED_TAGS:
                raise UnsupportedPage("UNSUPPORTED_ELEMENT")
            if tag not in _HEAD_TAGS:
                self._in_head = False
            self._close_implied(tag)
        node = Node(tag, attributes)
        before_content = len(self.stack) == 1 and not self.root.children
        in_head = self._in_head and len(self.stack) == 1
        if in_head or (before_content and not in_svg and tag in {"title", "meta"}):
            self.head.append(node)
        else:
            self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)
            if len(self.stack) > MAX_MARKUP_DEPTH:
                raise UnsupportedPage("MARKUP_TOO_DEEP")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        in_foreign_content = tag == "svg" or any(node.tag in {"svg", "math"} for node in self.stack)
        self.handle_starttag(tag, attrs)
        # HTML ignores the slash on its own elements. Only foreign elements can close themselves.
        if in_foreign_content and tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def _close_implied(self, tag: str) -> None:
        if tag in _ONLY_ONCE_OPEN and any(node.tag == tag for node in self.stack):
            raise UnsupportedPage("MISNESTED_MARKUP")
        if tag in _BLOCK_TAGS and self.stack[-1].tag == "p":
            self.stack.pop()
        elif tag in _BLOCK_TAGS and any(node.tag == "p" for node in self.stack):
            raise UnsupportedPage("MISNESTED_MARKUP")
        closes, containers = _IMPLIED_END.get(tag, _NOTHING_IMPLIED)
        for index in range(len(self.stack) - 1, 0, -1):
            open_tag = self.stack[index].tag
            if open_tag in containers:
                break
            if open_tag in closes:
                if any(node.tag not in _OPTIONAL_END for node in self.stack[index + 1 :]):
                    raise UnsupportedPage("MISNESTED_MARKUP")
                del self.stack[index:]
        if tag == "tr" and self.stack[-1].tag == "table":
            self._open_implied("tbody")
        elif tag in {"td", "th"} and self.stack[-1].tag in _ROW_GROUPS | {"table"}:
            if self.stack[-1].tag == "table":
                self._open_implied("tbody")
            self._open_implied("tr")
        elif self.stack[-1].tag in _TABLE_STRUCTURE_TAGS and tag not in _TABLE_CONTENT_TAGS:
            # A browser moves this element in front of the table.
            raise UnsupportedPage("MISNESTED_MARKUP")

    def _open_implied(self, tag: str) -> None:
        node = Node(tag, {})
        self.stack[-1].children.append(node)
        self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self._in_head = False
            return
        if tag in {"html", "body"} or tag in VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag.casefold() == tag:
                if any(node.tag not in _OPTIONAL_END for node in self.stack[index + 1 :]):
                    raise UnsupportedPage("MISNESTED_MARKUP")
                del self.stack[index:]
                return
        if tag == "p":
            self.stack[-1].children.append(Node("p", {}))

    def handle_data(self, data: str) -> None:
        parent = self.stack[-1]
        if not data.strip():
            if parent is self.root and (self._in_head or not self.root.children):
                return
        elif parent.tag in _TABLE_STRUCTURE_TAGS:
            raise UnsupportedPage("MISNESTED_MARKUP")
        elif parent is self.root:
            self._in_head = False
        parent.children.append(data)


def _parse(content: bytes) -> _PageParser:
    parser = _PageParser()
    try:
        text = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as error:
        raise UnsupportedPage("UNDECODABLE_MARKUP") from error
    parser.feed(text)
    parser.close()
    if any(node.tag not in _OPTIONAL_END for node in parser.stack[1:]):
        raise UnsupportedPage("UNCLOSED_MARKUP")
    return parser


def _text(node: Node) -> str:
    return "".join(child if isinstance(child, str) else _text(child) for child in node.children)


@dataclass(slots=True)
class _Renderer:
    source_path: str
    source_files: SourceFiles
    published_urls: Mapping[str, str]
    route_by_source: Mapping[str, str]
    script_prefix: str
    scripts: list[dict[str, object]] = field(default_factory=list)
    script_files: dict[str, bytes] = field(default_factory=dict)
    limitations: set[str] = field(default_factory=set)

    def url(self, reference: str) -> str:
        return rewrite_local_reference(
            self.source_path, reference, self.published_urls, self.route_by_source
        )

    def css(self, text: str) -> str:
        if _BODY_CHILD_SELECTOR.search(text):
            self.limitations.add("SOURCE_BODY_CHILD_SELECTOR_REQUIRES_REVIEW")

        def replace(match: re.Match[str]) -> str:
            reference = next((group for group in match.groups() if group), "")
            rewritten = self.url(reference)
            return match.group(0) if rewritten == reference else f"url({rewritten})"

        return _CSS_URL.sub(replace, text)

    def srcset(self, value: str) -> str:
        if "data:" in value:
            return value
        candidates = [candidate.split() for candidate in value.split(",") if candidate.strip()]
        return ", ".join(" ".join([self.url(parts[0]), *parts[1:]]) for parts in candidates)

    def native_attributes(self, attributes: Mapping[str, str | None]) -> dict[str, str]:
        native: dict[str, str] = {}
        for name, value in attributes.items():
            if _ATTRIBUTE_NAME.fullmatch(name) is None:
                # The DOM refuses to set such a name, although a parser accepts it.
                self.limitations.add("SOURCE_ATTRIBUTE_NAME_NOT_REPRODUCED")
                continue
            text = value or ""
            if name in _URL_ATTRIBUTES:
                text = self.url(text)
            elif name in {"srcset", "imagesrcset"}:
                text = self.srcset(text)
            elif name == "style":
                text = self.css(text)
            native["href" if name == "xlink:href" else name] = text
        return native

    def add_script(self, node: Node, script_type: str) -> None:
        is_module = script_type == "module"
        if script_type == "importmap":
            raise UnsupportedPage("IMPORT_MAP")
        if not is_module and "nomodule" in node.attributes:
            return
        source = node.attributes.get("src")
        entry: dict[str, object] = {}
        if source is not None:
            target = resolve_local_reference(self.source_path, source.strip())
            content = self.source_files.get(target) if target else None
            if content is not None and _DOCUMENT_WRITE.search(content.decode("utf-8", "replace")):
                raise UnsupportedPage("DOCUMENT_WRITE")
            if content is not None and target not in self.published_urls:
                # A browser cannot run this file as it is, so the script would do nothing.
                raise UnsupportedPage("UNSUPPORTED_MODULES")
            if target is None:
                self.limitations.add("EXTERNAL_SCRIPT_REQUIRES_NETWORK_AND_REVIEW")
            entry["src"] = self.url(source)
        else:
            code = _text(node)
            if not code.strip():
                return
            if _DOCUMENT_WRITE.search(code):
                raise UnsupportedPage("DOCUMENT_WRITE")
            if is_module and _MODULE_IMPORT.search(code):
                raise UnsupportedPage("INLINE_MODULE_IMPORT")
            name = f"{self.script_prefix}-{len(self.script_files) + 1}.js"
            self.script_files[f"public/page-scripts/{name}"] = code.encode("utf-8")
            entry["src"] = f"/page-scripts/{name}"
        for name, value in node.attributes.items():
            kept = name in {"type", "id", "crossorigin", "integrity", "referrerpolicy"}
            if (kept and value) or name.startswith("data-"):
                entry[name] = value or ""
        # Deferred and module scripts run after every ordinary script of the page.
        entry["deferred"] = is_module or (source is not None and "defer" in node.attributes)
        self.scripts.append(entry)

    def render(self, node: Node | str, *, in_svg: bool = False) -> str:
        if isinstance(node, str):
            return f"{{{_json(node)}}}"
        tag = node.tag
        if tag == "noscript":
            return ""
        if tag == "script":
            script_type = (node.attributes.get("type") or "").strip().casefold()
            if script_type in _CLASSIC_SCRIPT_TYPES or script_type in {"module", "importmap"}:
                self.add_script(node, script_type)
                return ""
            return self.raw_element(node, _text(node))
        if tag == "style":
            return self.raw_element(node, self.css(_text(node)))
        if tag == "template":
            return self.raw_element(node, "".join(map(self.serialize, node.children)))

        in_svg = in_svg or tag == "svg"
        children = node.children
        properties: list[str] = []
        if tag == "textarea":
            if text := _text(node).removeprefix("\n"):
                properties.append(f"defaultValue={{{_json(text)}}}")
            children = []
        elif tag == "select":
            selected = self.take_selected_options(node)
            if selected is not None:
                properties.append(f"defaultValue={{{_json(selected)}}}")
        elif tag in _TABLE_STRUCTURE_TAGS:
            children = [child for child in children if not isinstance(child, str) or child.strip()]
        rendered = "".join(self.render(child, in_svg=in_svg) for child in children)

        if tag not in _TYPED_TAGS:
            native = self.native_attributes(node.attributes)
            reference = f"{{ ref: sourceAttributes({_json(native)}) }}" if native else "null"
            content = f", <>{rendered}</>" if rendered else ""
            return f"{{createElement({_json(tag)}, {reference}{content})}}"

        untyped: dict[str, str | None] = {}
        for name, value in node.attributes.items():
            written = self.typed_attribute(node, name, value, in_svg=in_svg)
            if written is None:
                untyped[name] = value
            else:
                properties.append(written)
        if native := self.native_attributes(untyped):
            properties.append(f"ref={{sourceAttributes({_json(native)})}}")
        opening = " ".join([tag, *properties])
        if tag in VOID_TAGS or not rendered:
            return f"<{opening} />"
        return f"<{opening}>{rendered}</{tag}>"

    def raw_element(self, node: Node, content: str) -> str:
        """Keep text that JSX cannot hold: style sheets, templates, and data blocks."""

        native = self.native_attributes(node.attributes)
        reference = f" ref={{sourceAttributes({_json(native)})}}" if native else ""
        inner = f"dangerouslySetInnerHTML={{{{ __html: {_json(content)} }}}}"
        return f"<{node.tag}{reference} {inner} />"

    def serialize(self, node: Node | str) -> str:
        if isinstance(node, str):
            return html.escape(node, quote=False)
        content = (
            _text(node)
            if node.tag in {"script", "style"}
            else "".join(map(self.serialize, node.children))
        )
        attributes = "".join(
            f' {name}="{html.escape(value)}"'
            for name, value in self.native_attributes(node.attributes).items()
        )
        closing = "" if node.tag in VOID_TAGS else f"{content}</{node.tag}>"
        return f"<{node.tag}{attributes}>{closing}"

    def take_selected_options(self, select: Node) -> str | list[str] | None:
        """React selects options through the select element, so the options lose the attribute."""

        selected: list[str] = []
        pending: list[Node | str] = list(reversed(select.children))
        while pending:
            node = pending.pop()
            if isinstance(node, str):
                continue
            if node.tag == "option" and "selected" in node.attributes:
                del node.attributes["selected"]
                value = node.attributes.get("value")
                selected.append(
                    re.sub(r"\s+", " ", _text(node)).strip() if value is None else value
                )
            pending.extend(reversed(node.children))
        if not selected:
            return None
        return selected if "multiple" in select.attributes else selected[-1]

    def typed_attribute(
        self, node: Node, name: str, value: str | None, *, in_svg: bool
    ) -> str | None:
        """Write an attribute as JSX, or return None when it must be set natively."""

        tag = node.tag
        text = value or ""
        if name in _BOOLEAN_ATTRIBUTES and tag in _BOOLEAN_ATTRIBUTES[name][1]:
            return _BOOLEAN_ATTRIBUTES[name][0]
        if name in _NUMBER_ATTRIBUTES and re.fullmatch(r"[0-9]{1,6}", text):
            jsx_name, tags = _NUMBER_ATTRIBUTES[name]
            if tags is None or tag in tags:
                return f"{jsx_name}={{{int(text)}}}"
        if name == "value" and tag in {"input", "option"}:
            kind = (node.attributes.get("type") or "").strip().casefold()
            fixed = tag == "option" or kind in _FIXED_VALUE_INPUTS
            return f"{'value' if fixed else 'defaultValue'}={{{_json(text)}}}"
        if name == "type" and (
            tag == "input" or (tag == "button" and text.casefold() in _BUTTON_TYPES)
        ):
            return f"type={{{_json(text.casefold())}}}"
        if re.fullmatch(r"data-[a-z0-9-]+", name) or (in_svg and name in _SVG_STRING_ATTRIBUTES):
            return f"{name}={{{_json(text)}}}"
        if name in _STRING_ATTRIBUTES and value is not None:
            jsx_name, tags = _STRING_ATTRIBUTES[name]
            if tags is not None and tag not in tags:
                return None
            if name in _URL_ATTRIBUTES:
                # React rewrites or drops these two forms.
                if not text.strip() or text.strip().casefold().startswith("javascript:"):
                    return None
                text = self.url(text)
            return f"{jsx_name}={{{_json(text)}}}"
        return None


SOURCE_PAGE_RUNTIME = b"""import { useEffect, useLayoutEffect } from "react";

type Attributes = Record<string, string>;
type SourceScript = { src: string; deferred: boolean; [attribute: string]: string | boolean };
export type SourceDocument = {
  title: string;
  html: Attributes;
  body: Attributes;
  head: Array<{ tag: string; attributes: Attributes }>;
  scripts: SourceScript[];
};

/** Sets attributes exactly as the source page spells them, including inline event handlers. */
export function sourceAttributes(attributes: Attributes) {
  return (element: Element | null) => {
    if (element === null) return;
    for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  };
}

function settled(target: EventTarget): Promise<void> {
  return new Promise((resolve) => {
    target.addEventListener("load", () => resolve(), { once: true });
    target.addEventListener("error", () => resolve(), { once: true });
  });
}

async function styleSheetsReady(): Promise<void> {
  const links = document.querySelectorAll<HTMLLinkElement>('#root link[rel~="stylesheet"]');
  await Promise.all(Array.from(links, (link) => (link.sheet ? undefined : settled(link))));
}

async function runScripts(scripts: SourceScript[]): Promise<void> {
  if (document.readyState !== "complete") await settled(window);
  await styleSheetsReady();
  const ordered = [
    ...scripts.filter((script) => !script.deferred),
    ...scripts.filter((script) => script.deferred),
  ];
  for (const { deferred: _deferred, ...attributes } of ordered) {
    const element = document.createElement("script");
    element.async = false;
    for (const [name, value] of Object.entries(attributes)) {
      element.setAttribute(name, String(value));
    }
    const finished = settled(element);
    document.body.append(element);
    await finished;
  }
  // The browser sent these before the scripts existed, so the scripts receive them now.
  document.dispatchEvent(new Event("DOMContentLoaded", { bubbles: true }));
  window.dispatchEvent(new Event("load"));
}

let started = false;

/** Restores what the source page declares outside its markup, then runs its scripts once. */
export function useSourceDocument(source: SourceDocument): void {
  useLayoutEffect(() => {
    document.title = source.title;
    sourceAttributes(source.html)(document.documentElement);
    sourceAttributes(source.body)(document.body);
  }, []);
  useEffect(() => {
    if (started) return;
    started = true;
    for (const { tag, attributes } of source.head) {
      const element = document.createElement(tag);
      sourceAttributes(attributes)(element);
      document.head.append(element);
    }
    void runScripts(source.scripts);
  }, []);
}
"""

SOURCE_PAGE_FRAME = (
    b"type SourcePageFrameProps = { title: string; sourceUrl: string };\n\n"
    b"export function SourcePageFrame({ title, sourceUrl }: SourcePageFrameProps) {\n"
    b'  return <iframe sandbox="" className="source-page" '
    b"title={title} src={sourceUrl} />;\n"
    b"}\n"
)


def source_page_title(source_path: str, content: bytes) -> str:
    text = content.decode("utf-8", "replace")
    match = re.search(r"<title[^>]*>([^<]*)</title", text, re.IGNORECASE)
    title = re.sub(r"\s+", " ", html.unescape(match.group(1))).strip() if match else ""
    return title or PurePosixPath(source_path).stem


def render_frame_page(
    name: str, source_path: str, content: bytes, reason: str, directory: str = "source"
) -> RenderedPage:
    """Show the source document without letting it run anything."""

    title = source_page_title(source_path, content)
    source_url = f"/{directory}/{quote(source_path, safe='/-._~')}"
    component = (
        'import { useEffect } from "react";\n'
        'import { SourcePageFrame } from "../components/SourcePageFrame";\n\n'
        f"export default function {name}() {{\n"
        f"  useEffect(() => {{ document.title = {_json(title)}; }}, []);\n"
        f"  return <SourcePageFrame title={{{_json(title)}}} "
        f"sourceUrl={{{_json(source_url)}}} />;\n"
        "}\n"
    )
    return RenderedPage(title, component.encode("utf-8"), "source_document_frame", reason)


@dataclass(frozen=True, slots=True)
class PageMarkup:
    """A converted page before it is written, so that equal regions can be shared."""

    name: str
    title: str
    regions: tuple[tuple[str, str], ...]
    document: str
    scripts: dict[str, bytes]
    limitations: frozenset[str]

    def write(self, shared: Mapping[tuple[str, str], str] | None = None) -> RenderedPage:
        """Write the page module, using the named shared component for each listed region."""

        components = shared or {}
        used = sorted({components[region] for region in self.regions if region in components})
        markup = "".join(
            f"<{components[region]} />" if region in components else region[1]
            for region in self.regions
        )
        names = ["type SourceDocument", "useSourceDocument"]
        if "sourceAttributes(" in markup:
            names.insert(1, "sourceAttributes")
        imports = ['import { createElement } from "react";'] if "{createElement(" in markup else []
        imports.append(f'import {{ {", ".join(names)} }} from "../lib/source-page";')
        imports.extend(f'import {{ {name} }} from "../components/{name}";' for name in used)
        source = (
            "\n".join(imports) + "\n\n"
            f"const source: SourceDocument = {self.document};\n\n"
            f"export default function {self.name}() {{\n"
            "  useSourceDocument(source);\n"
            f"  return (\n    <>\n      {markup}\n    </>\n  );\n}}\n"
        )
        return RenderedPage(
            self.title,
            source.encode("utf-8"),
            "react_markup",
            None,
            self.scripts,
            self.limitations,
        )


def convert_page(
    name: str,
    source_path: str,
    source_files: SourceFiles,
    published_urls: Mapping[str, str],
    route_by_source: Mapping[str, str],
    script_prefix: str,
) -> PageMarkup:
    """Convert a page, or raise UnsupportedPage with the reason that it must stay a frame."""

    parser = _parse(source_files[source_path])
    renderer = _Renderer(source_path, source_files, published_urls, route_by_source, script_prefix)
    regions: list[tuple[str, str]] = []
    head: list[dict[str, object]] = []
    title = ""
    for node in parser.head:
        if node.tag == "title":
            title = title or re.sub(r"\s+", " ", _text(node)).strip()
        elif node.tag == "meta" and "http-equiv" in node.attributes:
            policy = (node.attributes["http-equiv"] or "").strip().casefold()
            if policy in {"refresh", "content-security-policy"}:
                raise UnsupportedPage("DOCUMENT_POLICY_OR_REFRESH")
        elif node.tag == "meta" and "charset" in node.attributes:
            continue
        elif node.tag == "meta" or (
            node.tag == "link"
            and "stylesheet" not in (node.attributes.get("rel") or "").casefold().split()
        ):
            head.append(
                {"tag": node.tag, "attributes": renderer.native_attributes(node.attributes)}
            )
        else:
            regions.append((node.tag, renderer.render(node)))
    for child in parser.root.children:
        regions.append(("" if isinstance(child, str) else child.tag, renderer.render(child)))

    if not parser.has_doctype:
        renderer.limitations.add("SOURCE_QUIRKS_MODE_NOT_REPRODUCED")
    if renderer.scripts:
        renderer.limitations.add("SOURCE_SCRIPTS_RUN_UNMODIFIED_IN_RECONSTRUCTION")
    if any(
        path.casefold().endswith(".css")
        and _BODY_CHILD_SELECTOR.search(content.decode("utf-8", "replace"))
        for path, content in source_files.items()
    ):
        renderer.limitations.add("SOURCE_BODY_CHILD_SELECTOR_REQUIRES_REVIEW")
    title = title or PurePosixPath(source_path).stem
    document = _json(
        {
            "title": title,
            "html": renderer.native_attributes(parser.html_attributes),
            "body": renderer.native_attributes(parser.root.attributes),
            "head": head,
            "scripts": renderer.scripts,
        }
    )
    return PageMarkup(
        name,
        title,
        tuple(regions),
        document,
        renderer.script_files,
        frozenset(renderer.limitations),
    )


def shared_region_name(tag: str, markup: str, taken: set[str]) -> str:
    base = f"{tag.capitalize()}Region"
    if base not in taken:
        return base
    return f"{base}{hashlib.sha256(markup.encode('utf-8')).hexdigest()[:8]}"


def write_shared_region(name: str, markup: str) -> bytes:
    imports: list[str] = []
    if "{createElement(" in markup:
        imports.append('import { createElement } from "react";')
    if "sourceAttributes(" in markup:
        imports.append('import { sourceAttributes } from "../lib/source-page";')
    prefix = "\n".join(imports) + "\n\n" if imports else ""
    return (
        f"{prefix}export function {name}() {{\n  return (\n    <>{markup}</>\n  );\n}}\n"
    ).encode()
