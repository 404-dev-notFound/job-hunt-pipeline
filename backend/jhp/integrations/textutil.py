"""Reduce untrusted HTML and text to plain data.

`html_to_text` never builds a DOM and never recurses: a streaming `html.parser` pass keeps visible text only,
drops script/style/template/head/iframe/object content, comments and hidden elements, and bounds both the
input it will look at and the text it returns. Markup that survives only because it was entity-encoded
(`&lt;script&gt;`) is defanged so the result can never be mistaken for HTML downstream.
"""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlsplit

_SPLIT = re.compile(r"\s+(?:-|\||\u2013|\u2014|at|@)\s+")


def alert_title_and_company(raw_title: str, url: str) -> tuple[str, str]:
    title = html_to_text(raw_title, max_chars=400).replace("\n", " ")
    parts = _SPLIT.split(title, maxsplit=1) if title else []
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return title, urlsplit(url).hostname or "unknown"


MAX_INPUT_CHARS = 2_000_000
DEFAULT_MAX_CHARS = 60_000

_SKIP_CONTENT = frozenset({"script", "style", "template", "head", "iframe", "object", "embed", "noscript", "svg", "math", "title"})
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_BLOCK = frozenset({
    "p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "ul", "ol", "li", "dl", "dt", "dd", "table",
    "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr", "pre", "blockquote", "form", "fieldset", "details", "summary",
})
_HIDDEN_STYLE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$))", re.I)
_TAGLIKE = re.compile(r"<\s*(?:[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?|/\s*[A-Za-z][A-Za-z0-9-]*\s*|!--.*?--|![A-Za-z][^<>]*)>", re.S)
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
_KEEP_CONTROL = frozenset({"\n", "\t"})
_HSPACE = re.compile(r"[^\S\n]+")


def clean_text(value: str) -> str:
    """Drop control, format (zero-width, bidi) and Unicode tag characters; keep newlines and tabs."""
    out = []
    for char in unicodedata.normalize("NFC", value):
        if char in _KEEP_CONTROL or unicodedata.category(char) not in _INVISIBLE_CATEGORIES:
            out.append(char)
    return "".join(out)


def defang_markup(text: str) -> str:
    """Replace the angle brackets of anything that still looks like an HTML tag with single angle quotes."""
    return _TAGLIKE.sub(lambda m: "‹" + m.group(0)[1:-1] + "›", text)


def tidy(text: str, max_chars: int) -> str:
    lines = (_HSPACE.sub(" ", line).strip() for line in text.replace("\r", "\n").split("\n"))
    kept = "\n".join(line for line in lines if line)
    return defang_markup(clean_text(kept))[:max_chars].strip()


def is_hidden_element(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    """True for elements whose content must never be read: script-like tags and anything marked hidden."""
    if tag in _SKIP_CONTENT:
        return True
    for name, value in attrs:
        if name == "hidden" or (name == "aria-hidden" and (value or "").strip().lower() == "true"):
            return True
        if name == "style" and value and _HIDDEN_STYLE.search(value):
            return True
    return False


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_stack: list[str] = []
        self._size = 0

    @property
    def _skipping(self) -> bool:
        return bool(self._skip_stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID:
            if not self._skipping and tag in _BLOCK:
                self.parts.append("\n")
            return
        if self._skipping:
            self._skip_stack.append(tag)
            return
        if is_hidden_element(tag, attrs):
            self._skip_stack.append(tag)
            return
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK and not self._skipping:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        if self._skipping:
            # Pop back to the matching open tag if it is on the stack; a stray close tag changes nothing.
            if tag in self._skip_stack:
                while self._skip_stack and self._skip_stack.pop() != tag:
                    pass
            return
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skipping or self._size > 4 * DEFAULT_MAX_CHARS * 4:
            return
        self._size += len(data)
        self.parts.append(data)


def html_to_text(html: str, max_chars: int = DEFAULT_MAX_CHARS, max_input_chars: int = MAX_INPUT_CHARS) -> str:
    """Visible text of `html`, one block per line, at most `max_chars` characters. Never raises on bad markup."""
    parser = _TextExtractor()
    try:
        parser.feed(html[:max_input_chars])
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        # html.parser can raise on pathological input; keep what was extracted so far.
        pass
    return tidy("".join(parser.parts), max_chars)
