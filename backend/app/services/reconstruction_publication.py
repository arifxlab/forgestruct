"""Decides which source files a generated project publishes, and at which address.

Everything under ``public/`` is served as it is, before any generated route or module. So a source
file there can hide a generated page or the entry module, and a server-side file there is disclosed.
This module is the only place that decides what goes into ``public/``:

- Only files that a browser can use are published. Every other file is listed, with a reason.
- A file is published once, at its source path, so that scripts that build an address at run time
  still find it. Pages are not published there, because the generated route serves them.
- Inert copies of source pages, and the files that they refer to, go to a separate directory.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Collection, Iterable, Mapping
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from backend.app.services.reconstruction_page_rendering import resolve_local_reference

PAGE_SUFFIXES = frozenset({".htm", ".html"})

SERVER_SIDE_SOURCE = "SERVER_SIDE_SOURCE_NOT_PUBLISHED"
SOURCE_CONFIGURATION = "SOURCE_CONFIGURATION_NOT_PUBLISHED"
SOURCE_MODULE = "SOURCE_MODULE_NOT_BROWSER_EXECUTABLE"
UNUSED_FILE = "SOURCE_FILE_NOT_USED_BY_THE_PAGES"
PATH_COLLISION = "SOURCE_ROOT_PATH_COLLISION"


def _suffixes(value: str) -> frozenset[str]:
    return frozenset(value.split())


_SERVER_SUFFIXES = _suffixes(
    ".ashx .asmx .asp .aspx .bash .bat .c .cc .cfc .cfm .cgi .class .clj .cmd .cpp .cs "
    ".cshtml .cxx .erb .ex .exs .go .groovy .h .haml .hpp .htaccess .htpasswd .ipynb .java "
    ".jsp .jspx .kt .kts .lua .php .php3 .php4 .php5 .php7 .phps .phtml .pl .pm .ps1 .psm1 "
    ".py .pyc .r .rb .rs .scala .sh .sql .swift .tf .tfvars .twig .vb .vbhtml .vbs .war .zsh"
)
_MODULE_SUFFIXES = _suffixes(
    ".astro .coffee .cts .jsx .less .map .mts .sass .scss .styl .svelte .ts .tsx .vue"
)
_BROWSER_SUFFIXES = _suffixes(
    ".aac .apng .avif .bmp .css .cur .eot .flac .gif .glb .gltf .ico .jfif .jpeg .jpg .js "
    ".json .m4a .m4v .mjs .mov .mp3 .mp4 .oga .ogg .ogv .opus .otf .png .svg .ttf .vtt .wasm "
    ".wav .webm .webmanifest .webp .woff .woff2"
)
_SCRIPT_SUFFIXES = frozenset({".js", ".mjs"})
# These are published by convention, without a reference from a page.
_WELL_KNOWN_FILES = frozenset({"browserconfig.xml", "humans.txt", "robots.txt", "sitemap.xml"})
_SERVER_DIRECTORIES = frozenset({"meta-inf", "web-inf", "cgi-bin"})
_CONFIGURATION_FILE = re.compile(
    r"(?:package(?:-lock)?|npm-shrinkwrap|composer|bower|angular|nx|lerna|turbo|vercel|now|firebase"
    r"|jsconfig|tsconfig(?:\..+)?|appsettings(?:\..+)?|nodemon|renovate|deno|global)\.jsonc?"
    r"|.+\.config\.(?:[cm]?[jt]s|json)|.+\.(?:test|spec|stories)\.[cm]?[jt]sx?"
    r"|(?:web|app|pom|build|phpunit)\.(?:config|xml)|(?:gulp|grunt)file\.js"
    r"|dockerfile(?:\..+)?|makefile|procfile|gemfile|rakefile|jenkinsfile|pipfile"
    r"|requirements(?:[-_.].+)?\.txt|.+\.(?:lock|lockb|toml|ini|cfg|conf|properties|env)"
)
# Ordinary names of configuration that a browser script may also load.
_AMBIGUOUS_JSON = frozenset(
    {"config.json", "database.json", "db.json", "settings.json", "users.json"}
)
_SERVER_MODULES = (
    "assert|bcrypt(?:js)?|body-parser|child_process|cluster|connect|cookie-parser|cors|dgram|dns"
    "|dotenv|express(?:-[a-z]+)*|fastify|fs|fs/promises|http|http2|https|jsonwebtoken|koa|knex"
    "|mongodb|mongoose|multer|mysql2?|net|nodemailer|os|passport|path|pg|process|redis|sequelize"
    "|sqlite3|better-sqlite3|tls|vm|worker_threads|zlib"
)
_SERVER_SCRIPT = re.compile(
    r"\A#!"
    rf"|\brequire\s*\(\s*['\"](?:node:[a-z/_]+|{_SERVER_MODULES})['\"]\s*\)"
    rf"|\b(?:from|import)\s*['\"](?:node:[a-z/_]+|{_SERVER_MODULES})['\"]"
)
_COMMON_MODULE = re.compile(r"\bmodule\.exports\b|^\s*exports\.\w+\s*=", re.MULTILINE)
_LIBRARY_GUARD = re.compile(r"\btypeof\s+(?:module|exports|define)\b")
_NAME = re.compile(r"[^\s\"'`()<>{}\[\]=/\\,;?#&|]+")
_CSS_REFERENCE = re.compile(
    r"url\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^'\")\s]*))\s*\)|@import\s+['\"]([^'\"]+)", re.IGNORECASE
)
_SCRIPT_REFERENCE = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"'\n]+)["']""")
_DOCUMENT_MARKUP = re.compile(r"<(?:!doctype|html|head|body|title)\b", re.IGNORECASE)


def _suffix(path: str) -> str:
    return PurePosixPath(path).suffix.casefold()


def _name(path: str) -> str:
    return PurePosixPath(path).name.casefold()


def is_page(path: str) -> bool:
    return _suffix(path) in PAGE_SUFFIXES


def _text(content: bytes) -> str:
    return content.decode("utf-8", "replace")


class _MentionedNames:
    """The file names that a set of source texts mentions, in any spelling a browser accepts."""

    def __init__(self, contents: Iterable[bytes]) -> None:
        self._text = "\n".join(unquote(html.unescape(_text(item))) for item in contents).casefold()
        self._names = set(_NAME.findall(self._text))

    def __contains__(self, path: str) -> bool:
        name = _name(path)
        return name in self._names or (_NAME.fullmatch(name) is None and name in self._text)


def fixed_exclusion(path: str) -> str | None:
    """Return why this kind of file is never published, whatever refers to it."""

    parts = PurePosixPath(path.casefold()).parts
    suffix = _suffix(path)
    if suffix in _SERVER_SUFFIXES or any(part in _SERVER_DIRECTORIES for part in parts[:-1]):
        return SERVER_SIDE_SOURCE
    if parts[-1] in {".htaccess", ".htpasswd"}:
        return SERVER_SIDE_SOURCE
    if any(part.startswith(".") and part != ".well-known" for part in parts):
        return SOURCE_CONFIGURATION
    if _CONFIGURATION_FILE.fullmatch(parts[-1]):
        return SOURCE_CONFIGURATION
    if suffix in _MODULE_SUFFIXES:
        return SOURCE_MODULE
    return None


def _is_server_script(text: str) -> bool:
    if _SERVER_SCRIPT.search(text):
        return True
    return bool(_COMMON_MODULE.search(text)) and not _LIBRARY_GUARD.search(text)


def classify_source_files(
    source_files: Mapping[str, bytes],
) -> tuple[list[str], list[str], dict[str, str]]:
    """Split source files into pages, browser assets, and files that are not published."""

    unpublished: dict[str, str] = {}
    documents: list[str] = []
    candidates: list[str] = []
    for path in source_files:
        if reason := fixed_exclusion(path):
            unpublished[path] = reason
        elif is_page(path):
            documents.append(path)
        else:
            candidates.append(path)

    linked_by_pages = _MentionedNames(source_files[path] for path in documents)
    for path in candidates:
        if (
            _suffix(path) in _SCRIPT_SUFFIXES
            and path not in linked_by_pages
            and _is_server_script(_text(source_files[path]))
        ):
            unpublished[path] = SERVER_SIDE_SOURCE
    candidates = [path for path in candidates if path not in unpublished]

    def texts(suffixes: Collection[str]) -> list[bytes]:
        return [source_files[path] for path in candidates if _suffix(path) in suffixes]

    page_texts = [source_files[path] for path in documents]
    named_by_scripts = _MentionedNames([*texts(_SCRIPT_SUFFIXES | {".json"}), *page_texts])
    named_anywhere = _MentionedNames(
        [*texts(_SCRIPT_SUFFIXES | {".json", ".css", ".svg", ".webmanifest"}), *page_texts]
    )
    assets: list[str] = []
    for path in candidates:
        published = path in named_anywhere or (
            _suffix(path) in _BROWSER_SUFFIXES and _name(path) not in _AMBIGUOUS_JSON
        )
        if published or _name(path) in _WELL_KNOWN_FILES or ".well-known/" in path.casefold():
            assets.append(path)
        else:
            unpublished[path] = UNUSED_FILE

    pages: list[str] = []
    for path in documents:
        # A fragment that only a script names is data for that script, not a page of the site.
        is_fragment = (
            _DOCUMENT_MARKUP.search(_text(source_files[path])) is None
            and PurePosixPath(_name(path)).stem != "index"
            and path in named_by_scripts
            and not _is_linked(path, documents, source_files)
        )
        (assets if is_fragment else pages).append(path)
    return pages, assets, unpublished


class _References(HTMLParser):
    """Collects what a page refers to, and whether it shows anything without running a script."""

    _HIDDEN = frozenset({"head", "noscript", "script", "style", "template", "title"})
    _VISIBLE = frozenset(
        {"audio", "button", "canvas", "embed", "hr", "iframe", "img", "input", "meter", "object"}
        | {"progress", "select", "svg", "textarea", "video"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[str] = []
        self.links: list[str] = []
        self.scripts: list[str | None] = []
        self.styles: list[str] = []
        self.has_content = False
        self._open: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        for name in ("src", "href", "poster", "data", "background", "xlink:href"):
            if values.get(name):
                self.references.append(values[name])
        for name in ("srcset", "imagesrcset"):
            if values.get(name) and "data:" not in values[name]:
                self.references.extend(
                    item.split()[0] for item in values[name].split(",") if item.strip()
                )
        if values.get("style"):
            self.styles.append(values["style"])
        if tag in {"a", "area"} and values.get("href"):
            self.links.append(values["href"])
        if tag == "script":
            self.scripts.append(values.get("src"))
        hidden_input = tag == "input" and values.get("type", "").casefold() == "hidden"
        if tag in self._VISIBLE and not hidden_input and not self._open:
            self.has_content = True
        if tag in self._HIDDEN:
            self._open.append(tag)
        elif tag == "body":
            self._open.clear()

    def handle_endtag(self, tag: str) -> None:
        if tag in self._open:
            del self._open[self._open.index(tag) :]

    def handle_data(self, data: str) -> None:
        if self._open and self._open[-1] == "style":
            self.styles.append(data)
        if not self._open and data.strip():
            self.has_content = True


def _references(content: bytes) -> _References:
    collector = _References()
    collector.feed(_text(content))
    collector.close()
    return collector


def _is_linked(path: str, documents: Iterable[str], source_files: Mapping[str, bytes]) -> bool:
    return any(
        resolve_local_reference(document, link) == path
        for document in documents
        for link in _references(source_files[document]).links
    )


def shows_content_without_scripts(content: bytes) -> bool:
    """Say whether a page shows anything if none of its scripts run."""

    return _references(content).has_content


def has_scripts(content: bytes) -> bool:
    return bool(_references(content).scripts)


def loads_react_modules(content: bytes) -> bool:
    return any(
        _suffix(urlsplit(source).path) in {".jsx", ".tsx"}
        for source in _references(content).scripts
        if source
    )


def has_runnable_script(
    path: str, source_files: Mapping[str, bytes], published: Collection[str]
) -> bool:
    """Say whether a browser can load at least one of the scripts of a page."""

    for source in _references(source_files[path]).scripts:
        if not source:
            return True
        target = resolve_local_reference(path, source)
        if target is None or target in published:
            return True
    return False


def _css_references(text: str) -> list[str]:
    return [next(filter(None, groups), "") for groups in _CSS_REFERENCE.findall(text)]


def inert_copy_closure(
    framed_pages: Iterable[str], source_files: Mapping[str, bytes], available: Collection[str]
) -> tuple[set[str], set[str]]:
    """Return what the inert copies need next to them, and what they address from the root."""

    beside: set[str] = set()
    from_root: set[str] = set()
    pending = list(framed_pages)
    while pending:
        path = pending.pop()
        if path in beside:
            continue
        beside.add(path)
        suffix = _suffix(path)
        if suffix in PAGE_SUFFIXES:
            page = _references(source_files[path])
            references = [*page.references, *_css_references("\n".join(page.styles))]
        elif suffix == ".css":
            references = _css_references(_text(source_files[path]))
        elif suffix in _SCRIPT_SUFFIXES:
            references = [
                item
                for item in _SCRIPT_REFERENCE.findall(_text(source_files[path]))
                if item.startswith((".", "/"))
            ]
        else:
            continue
        for reference in references:
            target = resolve_local_reference(path, reference)
            if target is None or target not in available:
                continue
            if urlsplit(reference.strip()).path.startswith("/"):
                from_root.add(target)
            else:
                pending.append(target)
    return beside, from_root


def unused_directory(preferred: str, source_files: Iterable[str]) -> str:
    """Return a top-level directory name that no source file uses."""

    taken = {path.split("/", 1)[0].casefold() for path in source_files}
    while preferred in taken:
        preferred = f"original-{preferred}"
    return preferred


def hides_generated_output(path: str, occupied: Collection[str]) -> bool:
    """Say whether a file at this public path would hide, or replace, something generated."""

    folded = path.casefold()
    return any(folded == item or item.startswith(f"{folded}/") for item in occupied)


def unpublished_entries(
    source_files: Mapping[str, bytes], reasons: Mapping[str, str]
) -> list[dict[str, str]]:
    return [
        {
            "path": path,
            "sha256": hashlib.sha256(source_files[path]).hexdigest(),
            "reason": reasons[path],
        }
        for path in sorted(reasons, key=lambda value: (value.casefold(), value))
    ]
