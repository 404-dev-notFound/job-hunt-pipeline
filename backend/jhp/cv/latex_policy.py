r"""Static policy for LaTeX files that reach the render sandbox (the user's own base .tex and every tailored .tex).

This is a screening layer, NOT the security boundary. TeX can build any control sequence at expansion time, so a
denylist can never be complete; the real barriers are the engine flags in render/watcher.py (-no-shell-escape,
openin_any=p, openout_any=p, no latexmkrc), the read-only container without network, the timeout/page/size caps and
the output PDF check. The scan refuses what is visibly dangerous or ambiguous before the file is ever queued:
I/O and token-building primitives, internal `@` helpers for input/name/open/read/write, expl3, all \pdf* primitives
except a few typesetting ones, form/JavaScript macros, non-http(s)/mailto link targets, `^^` notation, comment tricks
inside \url/\href, and packages outside an allow-list. A file that cannot be judged is refused.
render/texpolicy.py is a verbatim copy used inside the sandbox (backend/tests/render keeps them identical).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_TEX_BYTES = 1_000_000

# I/O, execution and token-building primitives. `\def`, `\let`, `\newcommand` stay legal (ordinary templates use them);
# without \csname, \catcode, \string and friends they cannot assemble a forbidden name.
FORBIDDEN_MACROS = frozenset({
    "write", "write18", "immediate", "openout", "openin", "read", "readline", "closein", "closeout", "newwrite",
    "newread", "include", "includeonly", "InputIfFileExists", "IfFileExists", "catcode", "csname", "endcsname",
    "string", "detokenize", "scantokens", "lccode", "uccode", "lowercase", "uppercase", "directlua", "luaexec",
    "latelua", "luadirect", "pdfshellescape", "ShellEscape", "shellescape", "special", "pdfliteral", "pdfprimitive",
    "primitive", "verb", "Verb", "lstinline", "path", "lstinputlisting", "verbatiminput", "VerbatimInput",
    "inputminted", "includegraphics", "includepdf", "endlinechar", "everyjob", "errhelp", "pdfsavepos",
    "usetikzlibrary", "tikzexternalize", "externaldocument", "bibliography", "addbibresource", "lstset", "attachfile",
    "embedfile", "textattachfile",
})
FORBIDDEN_MACROS = FORBIDDEN_MACROS | frozenset({
    "ExplSyntaxOn", "ExplSyntaxOff", "ProvidesExplPackage", "ProvidesExplClass", "ProvidesExplFile", "Acrobatmenu",
    "TextField", "CheckBox", "ChoiceMenu", "PushButton", "Submit", "Reset", "Form", "subimport", "import", "inputfrom",
    "subimportfrom", "includefrom", "pgfplotstableread", "pgfdeclareimage",
    # name builders: they assemble any forbidden command name at expansion time (\UseName{pdfobj}), so the names
    # themselves never appear in the file
    "UseName", "ExpandArgs", "IfCsExist", "ifcsname", "csuse", "csdef", "csgdef", "csletcs", "cslet", "cs_if_exist",
    "exp_args", "NewExpandableDocumentCommand", "filecontents", "meaning", "expanded", "unexpanded", "futurelet_name",
})
PDF_ALLOWED = frozenset({"pdfgentounicode", "pdfpagewidth", "pdfpageheight", "pdfminorversion", "pdfcompresslevel",
                         "pdfobjcompresslevel", "pdfsuppresswarningpagegroup"})
RISKY_AT_NAME = re.compile(r"input|nameuse|namedef|ifundefined|ifdefinable|open|read|write|iow|ior|file|include|shell|system|catcode|csname", re.I)
LINK_SCHEMES = frozenset({"http", "https", "mailto"})
INPUT_ALLOWED_ARGS = frozenset({"glyphtounicode"})
ALLOWED_CLASSES = frozenset({"article", "report", "book", "letter", "extarticle", "extreport", "memoir", "moderncv",
                             "scrartcl", "scrreprt", "scrbook"})
ALLOWED_PACKAGES = frozenset({
    "latexsym", "fullpage", "titlesec", "marvosym", "color", "xcolor", "verbatim", "enumitem", "hyperref", "fancyhdr",
    "babel", "tabularx", "ragged2e", "geometry", "inputenc", "fontenc", "lmodern", "array", "multicol", "parskip",
    "setspace", "amsmath", "amssymb", "textcomp", "url", "etoolbox", "calc", "ifthen", "xspace", "microtype",
    "paralist", "multirow", "booktabs", "longtable", "needspace", "cmap", "charter", "helvet", "mathptmx", "tgtermes",
    "tgheros", "tgpagella", "tgadventor", "tgbonum", "tgcursor", "iftex", "ifpdf", "graphicx", "tabular",
    "changepage", "titling", "soul", "ulem", "relsize", "lastpage", "pdfpages_disabled_placeholder", "sectsty",
    "wasysym", "ifxetex", "ifluatex", "bookman", "palatino", "newcent", "avant", "fontawesome", "fontawesome5",
    "academicons", "zi4", "inconsolata", "csquotes", "footmisc", "pdflscape", "lscape", "mdwlist",
})
# graphicx may load but \includegraphics is denied above; import, tikz and pgf are not allowed (they read other files).

_MACRO = re.compile(r"\\([A-Za-z@]+)")
_EXPL = re.compile(r"\\[A-Za-z@_]+:[A-Za-z]*")
_INPUT = re.compile(r"\\input(?![A-Za-z@])\s*(\{[^{}]*\}|[^\s{}\\]+)?")
_PACKAGE = re.compile(r"\\(usepackage|RequirePackage|documentclass|LoadClass)(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}")
_URLISH = re.compile(r"\\(url|href|nolinkurl)(?![A-Za-z@])")


@dataclass(frozen=True)
class PolicyViolation:
    code: str  # forbidden_macro | forbidden_package | bad_input | obfuscation | ambiguous_comment | too_large
    message: str
    line: int


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _strip_full_line_comments(tex: str) -> str:
    """Blank out lines that start with `%` (same length, so line numbers hold). Unambiguous: nothing is live there."""
    return "\n".join(" " * len(line) if line.lstrip().startswith("%") else line for line in tex.split("\n"))


def _raw_group(text: str, start: int) -> str | None:
    """Content of the {...} group at `start`, read without treating `%` as a comment."""
    i, n = start, len(text)
    while i < n and text[i] in " \t\r\n":
        i += 1
    if i >= n or text[i] != "{":
        return None
    depth, j = 0, i
    while j < n:
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
        j += 1
    return None


def _has_unescaped_percent(group: str) -> bool:
    return re.search(r"(?<!\\)%", group) is not None


def scan_tex(tex: str | bytes) -> list[PolicyViolation]:
    """Every policy violation in `tex` (empty list = acceptable). Never raises on hostile input."""
    if isinstance(tex, bytes):
        if len(tex) > MAX_TEX_BYTES:
            return [PolicyViolation("too_large", "LaTeX file is too large", 1)]
        try:
            text = tex.decode("utf-8")
        except UnicodeDecodeError:
            return [PolicyViolation("bad_input", "LaTeX file is not valid UTF-8", 1)]
    else:
        if len(tex.encode("utf-8", errors="replace")) > MAX_TEX_BYTES:
            return [PolicyViolation("too_large", "LaTeX file is too large", 1)]
        text = tex
    if "\x00" in text:
        return [PolicyViolation("bad_input", "LaTeX file contains a NUL byte", 1)]

    live = _strip_full_line_comments(text)
    found: list[PolicyViolation] = []
    for match in re.finditer(r"\^\^", live):
        found.append(PolicyViolation("obfuscation", "'^^' character notation is not allowed", _line_of(live, match.start())))
        break
    for match in _MACRO.finditer(live):
        name = match.group(1)
        if name in FORBIDDEN_MACROS or _risky_name(name):
            found.append(PolicyViolation("forbidden_macro", f"\\{name[:30]} is not allowed", _line_of(live, match.start())))
    for match in _EXPL.finditer(live):
        found.append(PolicyViolation("forbidden_macro", "expl3-style commands are not allowed", _line_of(live, match.start())))
        break
    found.extend(_input_violations(live))
    found.extend(_package_violations(live))
    found.extend(_comment_ambiguities(live))
    return found


def _risky_name(name: str) -> bool:
    if name.startswith("pdf"):
        return name not in PDF_ALLOWED
    return "@" in name and RISKY_AT_NAME.search(name) is not None


def _input_violations(live: str) -> list[PolicyViolation]:
    out = []
    for match in _INPUT.finditer(live):
        arg = (match.group(1) or "").strip("{} \t")
        if arg not in INPUT_ALLOWED_ARGS:
            out.append(PolicyViolation("forbidden_macro", "\\input is only allowed for glyphtounicode", _line_of(live, match.start())))
    return out


def _package_violations(live: str) -> list[PolicyViolation]:
    out = []
    for match in _PACKAGE.finditer(live):
        kind, names = match.group(1), match.group(2)
        allowed = ALLOWED_CLASSES if kind in {"documentclass", "LoadClass"} else ALLOWED_PACKAGES
        for raw in names.split(","):
            name = raw.strip()
            if name and name not in allowed:
                out.append(PolicyViolation("forbidden_package", f"package or class '{name[:40]}' is not on the allow-list",
                                           _line_of(live, match.start())))
    return out


def _comment_ambiguities(live: str) -> list[PolicyViolation]:
    out = []
    for match in _URLISH.finditer(live):
        group = _raw_group(live, match.end())
        if group is None or _has_unescaped_percent(group):
            out.append(PolicyViolation("ambiguous_comment", "a % inside \\url/\\href cannot be judged safely",
                                       _line_of(live, match.start())))
        elif (scheme := re.match(r"\s*([A-Za-z][A-Za-z0-9+.-]*):", group)) and scheme.group(1).lower() not in LINK_SCHEMES:
            out.append(PolicyViolation("forbidden_url", "link targets must be http, https or mailto", _line_of(live, match.start())))
    return out


def is_safe_spool_name(name: str) -> bool:
    return re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", name) is not None and name not in {"request.json", "result.json"}
