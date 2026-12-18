"""Check a tailored LaTeX CV against the base CV, then build it."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from pypdf import PdfReader

HEADER_MARKER = "%-----------ABOUT ME"
BODY_MARKER = r"\begin{document}"
MAX_CV_PAGES = 2  # the base CV is 2 pages; a tailored one may not be longer
REQUIRED_TEXT = os.environ.get("JHP_CONTACT_EMAIL", "jane.doe@example.com")
BUILD_TIMEOUT_S = 180
DIMENSION = re.compile(r"-?\d+(?:\.\d+)?\s*(?:pt|in|em|ex|cm|mm)\b")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
UNESCAPED = re.compile(r"(?<!\\)[&#%]")
AUX_SUFFIXES = (".aux", ".log", ".out")
DANGEROUS = re.compile(r"\\(write18|input|include|openout|openin|immediate|read|catcode|def|let|"
                       r"newcommand|renewcommand|usepackage|special)(?![A-Za-z])")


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


def check_tex(base_tex: str, tailored_tex: str) -> list[str]:
    base_tex = base_tex.replace("\r\n", "\n")
    tailored_tex = tailored_tex.replace("\r\n", "\n")
    problems: list[str] = []
    if HEADER_MARKER not in tailored_tex:
        problems.append("header: summary marker missing")
    elif tailored_tex.split(HEADER_MARKER, 1)[0] != base_tex.split(HEADER_MARKER, 1)[0]:
        problems.append("header: preamble or contact line changed")
    sections = re.findall(r"\\section\{([^}]*)\}", "\n".join(_code_lines(tailored_tex)))
    if sections != re.findall(r"\\section\{([^}]*)\}", "\n".join(_code_lines(base_tex))):
        problems.append(f"section order changed: {sections}")
    if _subheadings(tailored_tex) != _subheadings(base_tex):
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


def _last_error(log_path: Path) -> str:
    if not log_path.exists():
        return "no log"
    errors = [line for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.startswith("!")]
    return errors[0] if errors else "pdflatex failed"


def build_cv(tailored_tex_path: str, max_pages: int = MAX_CV_PAGES) -> tuple[bool, str]:
    tex = Path(tailored_tex_path)
    pdf, log = tex.with_suffix(".pdf"), tex.with_suffix(".log")
    if pdf.exists():
        pdf.unlink()
    try:
        proc = subprocess.run(
            ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", tex.name],
            cwd=tex.parent, capture_output=True, timeout=BUILD_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"pdflatex could not run: {exc}"
    if proc.returncode != 0 or not pdf.exists():
        return False, f"pdflatex error: {_last_error(log)}"
    reader = PdfReader(str(pdf))
    if len(reader.pages) > max_pages:
        return False, f"CV is {len(reader.pages)} pages (max {max_pages})"
    if REQUIRED_TEXT not in reader.pages[0].extract_text():
        return False, "contact email not extractable from PDF"
    for suffix in AUX_SUFFIXES:
        tex.with_suffix(suffix).unlink(missing_ok=True)
    return True, str(pdf)


def tailor_or_fallback(base_tex: str, tailored_tex: str, folder: str) -> dict[str, Any]:
    out_dir = Path(folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    tex_path = out_dir / "cv.tex"
    problems = check_tex(base_tex, tailored_tex)
    if not problems:
        tex_path.write_text(tailored_tex, encoding="utf-8")
        ok, result = build_cv(str(tex_path))
        if ok:
            return {"cv_path": result, "cv_flag": "tailored"}
        problems = [result]
    tex_path.write_text(base_tex, encoding="utf-8")
    ok, result = build_cv(str(tex_path))
    if not ok:
        return {"cv_path": "", "cv_flag": f"CV: build failed – {result}"}
    return {"cv_path": result, "cv_flag": f"CV: base used – {problems[0]}"}
