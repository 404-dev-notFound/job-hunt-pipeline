"""One-time bootstrap of a base .tex for users who only have a PDF/DOCX (house rule: output is LaTeX on the user's
own file, so such users get a file once, built deterministically from their CONFIRMED facts).

The template below is self-written for this project (no third-party template is bundled). No model writes any
LaTeX: every value is escaped plain text from a fact card; facts the layout has no place for are left out, never
invented. The result is stored as the user's `base_cv_tex` and is theirs to edit from then on.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from contracts.models import FactCard

from jhp.cv.latex_text import UnrenderableText, escape_latex

PREAMBLE = r"""\documentclass[11pt,letterpaper]{article}
\usepackage[margin=0.7in]{geometry}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{lmodern}
\usepackage{enumitem}
\input{glyphtounicode}
\pdfgentounicode=1
\pagestyle{empty}
\setlength{\parindent}{0pt}
\newcommand{\resumeItem}[1]{\item #1}
\newcommand{\resumeSubheading}[4]{\item[] \textbf{#1} \hfill #2 \\ \textit{#3} \hfill \textit{#4}}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0.15in, label={}, itemsep=2pt]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}[itemsep=0pt]}
\newcommand{\resumeItemListEnd}{\end{itemize}}
"""
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_YM = re.compile(r"^(\d{4})-(\d{2})$")


def _s(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _e(value: Any) -> str:
    try:
        return escape_latex(_s(value))
    except UnrenderableText:
        return ""


def fmt_date(value: Any) -> str:
    text = _s(value)
    m = _YM.match(text)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}"
    return text.replace("\u2013", "-").replace("\u2014", "-")


def _dates(data: dict[str, Any]) -> str:
    start, end = fmt_date(data.get("start")), fmt_date(data.get("end")) or "Present"
    return f"{start} - {end}" if start else ""


def _kind(cards: Sequence[FactCard], kind: str) -> list[FactCard]:
    return [c for c in cards if c.kind == kind and c.status == "confirmed"]


def _norm(value: Any) -> str:
    return " ".join(_s(value).casefold().split())


def _bullets_for(cards: Sequence[FactCard], *names: str) -> list[str]:
    """Bullet facts whose employer/entry/name IS one of `names` (normalised equality, or one `a | b` segment of an entry)."""
    keys = {_norm(n) for n in names if _norm(n)}
    out = []
    for c in _kind(cards, "bullet"):
        owners = {_norm(c.data.get("employer")), _norm(c.data.get("name"))}
        owners |= {_norm(part) for part in _s(c.data.get("entry")).split("|")}
        if keys & (owners - {""}) and _s(c.data.get("text")):
            out.append(_s(c.data["text"]))
    return out


def _entry(heading: str, bullets: list[str]) -> str:
    lines = [heading]
    if bullets:
        lines.append(r"\resumeItemListStart")
        lines.extend(f"\\resumeItem{{{_e(b)}}}" for b in bullets if _e(b))
        lines.append(r"\resumeItemListEnd")
    return "\n".join(lines)


def _section(title: str, entries: list[str]) -> str:
    if not entries:
        return ""
    return f"\\section*{{{title}}}\n\\resumeSubHeadingListStart\n" + "\n".join(entries) + "\n\\resumeSubHeadingListEnd\n"


def bootstrap_base_tex(cards: Sequence[FactCard]) -> str:
    """Base .tex from confirmed facts only. Raises ValueError when there is nothing to build a CV from."""
    contact = next(iter(_kind(cards, "contact")), None)
    name = _e(contact.data.get("name")) if contact else ""
    if not name:
        raise ValueError("a confirmed contact fact with a name is needed")
    line = " $|$ ".join(_e(contact.data.get(k)) for k in ("email", "phone", "location", "link") if _e(contact.data.get(k)))
    head = f"\\begin{{center}}\n\\textbf{{\\Large {name}}}\\\\\n{line}\n\\end{{center}}\n"
    exp = [_entry(f"\\resumeSubheading{{{_e(c.data.get('title'))}}}{{{_e(_dates(c.data))}}}{{{_e(c.data.get('employer'))}}}{{{_e(c.data.get('location'))}}}",
                  _bullets_for(cards, _s(c.data.get("employer")))) for c in _kind(cards, "experience") if _e(c.data.get("employer"))]
    edu = [_entry(f"\\resumeSubheading{{{_e(c.data.get('institution') or c.data.get('school'))}}}{{{_e(_dates(c.data))}}}{{{_e(c.data.get('degree'))}}}{{{_e(c.data.get('location'))}}}", [])
           for c in _kind(cards, "education") if _e(c.data.get("institution") or c.data.get("school"))]
    proj = [_entry(f"\\resumeSubheading{{{_e(c.data.get('name'))}}}{{{_e(_dates(c.data))}}}{{{_e(c.data.get('description'))}}}{{}}",
                   _bullets_for(cards, _s(c.data.get("name")))) for c in _kind(cards, "project") if _e(c.data.get("name"))]
    skills = [_e(c.data.get("name")) for c in _kind(cards, "skill") if _e(c.data.get("name"))]
    body = head + _section("Experience", exp) + _section("Education", edu) + _section("Projects", proj)
    if skills:
        body += "\\section*{Technical Skills}\n\\begin{itemize}[leftmargin=0.15in, label={}]\n\\item \\textbf{Skills:} " + ", ".join(skills) + "\n\\end{itemize}\n"
    return PREAMBLE + "\n\\begin{document}\n" + body + "\n\\end{document}\n"
