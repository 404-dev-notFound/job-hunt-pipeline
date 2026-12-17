"""Structural guard for a tailored LaTeX CV against the base CV (ported from backend/cv_guard.py).

Behaviour for base files that carry the `%-----------ABOUT ME` marker is unchanged. Files without the marker are
checked in generic mode: everything before the first section is the immutable header. Compiling is not done here:
it goes through the render sidecar (jhp.cv.render_client).
"""

from __future__ import annotations

import re

from jhp.cv.slots import parse_slots

HEADER_MARKER = "%-----------ABOUT ME"
BODY_MARKER = r"\begin{document}"
MAX_CV_PAGES = 2  # the base CV is 2 pages; a tailored one may not be longer
DIMENSION = re.compile(r"-?\d+(?:\.\d+)?\s*(?:pt|in|em|ex|cm|mm)\b")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
UNESCAPED = re.compile(r"(?<!\\)[&#%]")
DANGEROUS = re.compile(r"\\(write18|write|input|include|openout|openin|immediate|read|readline|catcode|def|edef|gdef|xdef|let|"
                       r"newcommand|renewcommand|usepackage|RequirePackage|special|csname|scantokens|directlua|"
                       r"ShellEscape|includegraphics|verb)(?![A-Za-z])")


def _body(tex: str) -> str:
    return tex.split(BODY_MARKER, 1)[1] if BODY_MARKER in tex else tex


def _code_lines(tex: str) -> list[str]:
    return [line for line in _body(tex).splitlines() if not line.strip().startswith("%")]


def _numbers(tex: str) -> set[str]:
    text = DIMENSION.sub(" ", "\n".join(_code_lines(tex)))
    return set(NUMBER.findall(text))


def _brace_group(text: str, start: int) -> tuple[str, int]:
    """Return the content of the {...} group starting at/after `start`, and the index after it."""
    i = start
    while i < len(text) and text[i].isspace():
        i += 1
    if i >= len(text) or text[i] != "{":
        raise ValueError("expected '{'")
    depth, j = 0, i
    while j < len(text):
        if text[j] == "{" and text[j - 1] != "\\":
            depth += 1
        elif text[j] == "}" and text[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    raise ValueError("unbalanced braces")


def _subheadings(tex: str) -> list[tuple[str, ...]]:
    body = "\n".join(_code_lines(tex))
    out = []
    for match in re.finditer(r"\\resumeSubheading(?![A-Za-z])", body):
        pos, groups = match.end(), []
        try:
            for _ in range(4):
                group, pos = _brace_group(body, pos)
                groups.append(" ".join(group.split()))
        except ValueError:
            groups.append("<unparseable>")
        out.append(tuple(groups))
    return out


_SECTION = re.compile(r"\\(?:cv)?section\*?\{([^}]*)\}")


def _generic_header(tex: str) -> str:
    """Everything before the first section: preamble, name, contact block. Immutable by construction."""
    match = re.search(r"\\(?:cv)?section\*?\{", tex)
    return tex if match is None else tex[:match.start()]


def _entry_headers(tex: str) -> list[str]:
    return [entry.header for entry in parse_slots(tex).entries]


def check_tex(base_tex: str, tailored_tex: str) -> list[str]:
    base_tex = base_tex.replace("\r\n", "\n")
    tailored_tex = tailored_tex.replace("\r\n", "\n")
    problems: list[str] = []
    if HEADER_MARKER in base_tex or HEADER_MARKER in tailored_tex:
        if HEADER_MARKER not in tailored_tex:
            problems.append("header: summary marker missing")
        elif tailored_tex.split(HEADER_MARKER, 1)[0] != base_tex.split(HEADER_MARKER, 1)[0]:
            problems.append("header: preamble or contact line changed")
    elif _generic_header(tailored_tex) != _generic_header(base_tex):
        problems.append("header: preamble or contact line changed")
    sections = _SECTION.findall("\n".join(_code_lines(tailored_tex)))
    if sections != _SECTION.findall("\n".join(_code_lines(base_tex))):
        problems.append(f"section order changed: {sections}")
    if _subheadings(tailored_tex) != _subheadings(base_tex) or _entry_headers(tailored_tex) != _entry_headers(base_tex):
        problems.append("subheading changed (role, employer, dates, education or award)")
    new_numbers = sorted(_numbers(tailored_tex) - _numbers(base_tex))
    if new_numbers:
        problems.append(f"new numbers not in base CV: {', '.join(new_numbers)}")
    base_cmds = DANGEROUS.findall("\n".join(_code_lines(base_tex)))
    new_cmds = DANGEROUS.findall("\n".join(_code_lines(tailored_tex)))
    extra = sorted(set(c for c in new_cmds if new_cmds.count(c) > base_cmds.count(c)))
    if extra:
        problems.append(f"command not allowed in a tailored CV: {', '.join(extra)}")
    for n, line in enumerate(_code_lines(tailored_tex), start=1):
        if UNESCAPED.search(line):
            problems.append(f"unescaped & # or % in body line {n}: {line.strip()[:80]}")
            break
    return problems
