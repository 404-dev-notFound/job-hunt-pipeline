"""LaTeX text helpers: escaping model wording, projecting LaTeX source to plain text, brace matching.

Everything the renderer writes into a user's .tex goes through escape_latex. latex_to_text is the inverse
projection used for diffs, prompts and grounding; it never executes or expands anything.
"""
from __future__ import annotations

import re
import unicodedata

# The ten characters TeX treats specially in body text (BD 5.5): never concatenated unescaped.
_ESCAPES: dict[str, str] = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
# Typographic characters with a safe ASCII/LaTeX spelling. Anything else outside Latin-1 is refused.
_TYPOGRAPHY: dict[str, str] = {
    "\u2018": "`",
    "\u2019": "'",
    "\u201c": "``",
    "\u201d": "''",
    '"': "''",
    "\u00a0": "~",
    "\u2026": r"\ldots{}",
    "\u2013": "--",
    "\u2014": "---",
    "\u2022": r"\textbullet{}",
    "\u00b7": r"\textperiodcentered{}",
}
MAX_CODEPOINT = 0xFF


class UnrenderableText(ValueError):
    """Wording contains a character the renderer will not write (control, non-Latin-1, unpaired surrogate)."""


def escape_latex(text: str) -> str:
    out: list[str] = []
    for ch in unicodedata.normalize("NFC", text):
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ch in _TYPOGRAPHY:
            out.append(_TYPOGRAPHY[ch])
        elif ch in "\n\r\t":
            out.append(" ")
        elif ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ord(ch) > MAX_CODEPOINT:
            raise UnrenderableText(f"character U+{ord(ch):04X} cannot be written to the CV")
        else:
            out.append(ch)
    return re.sub(r" {2,}", " ", "".join(out)).strip()


def mask_comments(tex: str) -> str:
    """Same length as `tex`, with every unescaped `%` comment replaced by spaces (offsets stay valid)."""
    out: list[str] = []
    i, n = 0, len(tex)
    while i < n:
        ch = tex[i]
        if ch == "\\" and i + 1 < n:
            out.append(tex[i:i + 2])
            i += 2
        elif ch == "%":
            j = tex.find("\n", i)
            j = n if j == -1 else j
            out.append(" " * (j - i))
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def brace_group(masked: str, start: int) -> tuple[int, int] | None:
    """Span (inner_start, inner_end) of the {...} group opening at the first non-space char at/after `start`.

    `masked` must come from mask_comments. Returns None when there is no group or it is unbalanced.
    """
    i, n = start, len(masked)
    while i < n and masked[i] in " \t\r\n":
        i += 1
    if i >= n or masked[i] != "{":
        return None
    depth, j = 0, i
    while j < n:
        ch = masked[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1, j
        j += 1
    return None


# Commands whose argument is not visible text.
_DROP_ARG = frozenset({
    "vspace", "hspace", "vskip", "hskip", "phantom", "label", "ref", "cite", "pagestyle", "thispagestyle",
    "setlength", "addtolength", "hypersetup", "needspace", "color", "pagecolor", "includegraphics", "input",
    "include", "linespread", "renewcommand", "newcommand", "usepackage",
})
_TWO_ARGS_KEEP_SECOND = frozenset({"href", "textcolor", "colorbox"})
_SYMBOLS = {
    "textbackslash": "\\", "textasciitilde": "~", "textasciicircum": "^", "ldots": "...", "dots": "...",
    "textbullet": "*", "textperiodcentered": "·", "LaTeX": "LaTeX", "TeX": "TeX", "&": "&", "%": "%", "$": "$",
    "#": "#", "_": "_", "{": "{", "}": "}", "textbar": "|", "textendash": "-", "textemdash": "-",
}
_MACRO = re.compile(r"\\([A-Za-z]+\*?|.)")


def latex_to_text(src: str) -> str:
    """Plain-text projection of LaTeX source for diffs, prompts and claims. Lossy by design, never expands macros."""
    return " ".join(_project(mask_comments(src)).split())


def _project(masked: str) -> str:
    out: list[str] = []
    i, n = 0, len(masked)
    while i < n:
        ch = masked[i]
        if ch == "\\":
            m = _MACRO.match(masked, i)
            if not m:
                i += 1
                continue
            name = m.group(1)
            i = m.end()
            if name == "\\":
                out.append(" ")
            elif name in _SYMBOLS:
                out.append(_SYMBOLS[name])
            elif name.rstrip("*") in _DROP_ARG:
                i = _skip_optional(masked, i)
                group = brace_group(masked, i)
                i = group[1] + 1 if group else i
            elif name in _TWO_ARGS_KEEP_SECOND:
                group = brace_group(masked, i)
                i = group[1] + 1 if group else i
            elif len(name) == 1 and not name.isalpha():
                out.append("" if name == "-" else " ")
            else:
                i = _skip_optional(masked, i)
        elif ch in "{}":
            i += 1
        elif ch == "$":
            i += 1
        elif ch == "~":
            out.append(" ")
            i += 1
        elif masked.startswith("---", i):
            out.append("-")
            i += 3
        elif masked.startswith("--", i):
            out.append("-")
            i += 2
        elif masked.startswith("``", i):
            out.append('"')
            i += 2
        elif masked.startswith("''", i):
            out.append('"')
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _skip_optional(masked: str, i: int) -> int:
    j = i
    while j < len(masked) and masked[j] in " \t":
        j += 1
    if j < len(masked) and masked[j] == "[":
        end = masked.find("]", j)
        if end != -1:
            return end + 1
    return i


def normalize_ws(text: str) -> str:
    return " ".join(text.split())
