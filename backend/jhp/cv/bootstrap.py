"""Base .tex for users who only have a PDF/DOCX, built deterministically from their CONFIRMED facts.

The template is self-written for this project (no third-party template is bundled) and loads only packages the render
image has. No model writes any LaTeX: every value is escaped plain text from a fact card. Every confirmed fact is
placed: a key the layout has no field for is printed as `Label: value`, a bullet of no known entry goes to
"Additional Information". The one exception is a bullet whose own job or project the user did not confirm.

Editable slots (jhp.cv.slots): the summary, every bullet and every skills line. Names, dates and headings are not.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from contracts.models import FactCard

from jhp.cv import fact_groups as fg
from jhp.cv.latex_text import MAX_CODEPOINT, escape_latex

STANDARD, COMPACT = "standard layout", "10pt text"
_TWO_LINES = r"\item[] \textbf{#1} \hfill #2 \\ \textit{#3} \hfill \textit{#4}"
_ONE_LINE = r"\item[] \textbf{#1}, \textit{#3} \hfill \textit{#4}\quad #2"
_HALF_POINT = r"\renewcommand{\normalsize}{\fontsize{10.5}{12.6}\selectfont}"  # the article class has only 10, 11 and 12pt
_LAYOUT = {
    STANDARD: {"SIZE": "11pt", "BODY": "", "MARGIN": "0.7in", "FONT": "charter", "LINES": "1", "SECTION": "9pt", "ENTRY": "4pt", "ITEM": "1pt",
               "NOTE": r"\small", "HEADING": _TWO_LINES},
    "tighter spacing": {"SIZE": "11pt", "BODY": "", "MARGIN": "0.6in", "FONT": "charter", "LINES": "1", "SECTION": "6pt", "ENTRY": "2pt", "ITEM": "0pt",
                        "NOTE": r"\small", "HEADING": _TWO_LINES},
    "narrow margins": {"SIZE": "11pt", "BODY": "", "MARGIN": "0.5in", "FONT": "charter", "LINES": "0.95", "SECTION": "4pt", "ENTRY": "1pt", "ITEM": "0pt",
                       "NOTE": r"\small", "HEADING": _ONE_LINE},
    "10.5pt text": {"SIZE": "10pt", "BODY": _HALF_POINT, "MARGIN": "0.5in", "FONT": "mathptmx", "LINES": "0.95", "SECTION": "4pt", "ENTRY": "1pt",
                    "ITEM": "0pt", "NOTE": r"\normalsize", "HEADING": _ONE_LINE},
    COMPACT: {"SIZE": "10pt", "BODY": "", "MARGIN": "0.5in", "FONT": "mathptmx", "LINES": "0.95", "SECTION": "3pt", "ENTRY": "0pt", "ITEM": "0pt",
              "NOTE": r"\normalsize", "HEADING": _ONE_LINE},
}
DENSITIES = tuple(_LAYOUT)  # roomiest first. Text is never below 10pt and margins never below 0.5in
PREAMBLE = r"""\documentclass[@SIZE@,letterpaper]{article}
\usepackage[margin=@MARGIN@]{geometry}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{@FONT@}
\usepackage{enumitem}
\usepackage{titlesec}
\usepackage[hidelinks]{hyperref}
\input{glyphtounicode}
\pdfgentounicode=1
\pagestyle{empty}
\setlength{\parindent}{0pt}
\raggedbottom
\linespread{@LINES@}
@BODY@
\titleformat{\section}{\large\bfseries}{}{0pt}{}[\titlerule]
\titlespacing*{\section}{0pt}{@SECTION@}{2pt}
\newcommand{\resumeItem}[1]{\item{}#1}
\newcommand{\resumeSubheading}[4]{@HEADING@}
\newcommand{\resumeEntry}[2]{\item[] \textbf{#1} \hfill #2}
\newcommand{\resumePlainEntry}[2]{\item[] #1 \hfill #2}
\newcommand{\resumeNote}[1]{\\ {@NOTE@ #1}}
\newcommand{\resumeSubHeadingListStart}{\begin{itemize}[leftmargin=0pt, label={}, topsep=0pt, parsep=0pt, itemsep=@ENTRY@]}
\newcommand{\resumeSubHeadingListEnd}{\end{itemize}}
\newcommand{\resumeItemListStart}{\begin{itemize}[leftmargin=0.18in, label=\textbullet, topsep=@ITEM@, parsep=0pt, itemsep=@ITEM@]}
\newcommand{\resumeItemListEnd}{\end{itemize}}
"""
SECTIONS = (("experience", "Experience"), ("education", "Education"), ("project", "Projects"), ("skill", "Technical Skills"),
            ("certification", "Certifications"), ("award", "Awards"), ("language", "Spoken Languages"))
CONTACT_FIELDS = ("name", "location", "email", "phone")
SUMMARY_KEYS = ("summary", "profile", "objective", "about")
_ENTRY_IDS = {"experience": "exp", "project": "proj"}  # as jhp.cv.slots numbers them
ITEM_KEYS = frozenset({"items", "skills", "list", "values", "name", "skill", "keywords"})
LABEL_KEYS = ("category", "label", "group", "name")
ACRONYMS = {w.lower(): w for w in ("AI", "ML", "LLM", "LLMs", "NLP", "MLOps", "DevOps", "SQL", "API", "APIs", "AWS", "GCP", "CI", "CD",
                                    "UI", "UX", "CGPA", "GPA", "URL", "ID", "OCR", "ETL", "BI", "QA", "HR", "IT")}
MIN_SUMMARY = 20
_SPELLINGS = str.maketrans({
    "\u2192": "->", "\u2190": "<-", "\u21d2": "=>", "\u2265": ">=", "\u2264": "<=", "\u2248": "~", "\u2212": "-", "\u2010": "-", "\u2011": "-",
    "\u2015": "-", "\u20ac": "EUR ", "\u20b9": "INR ", "\u2122": "(TM)", "\u25cf": "\u2022", "\u25aa": "\u2022", "\u2032": "'", "\u2033": '"',
    "\u0141": "L", "\u0142": "l", "\u0110": "D", "\u0111": "d", "\u0131": "i", "\u0152": "OE", "\u0153": "oe", "\u200b": "", "\u2009": " ", "\u202f": " ",
})
_KEPT = frozenset("\u2018\u2019\u201c\u201d\u2026\u2013\u2014\u2022")  # escape_latex has its own spelling for these
_URL = re.compile(r"^(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[A-Za-z0-9._~/+=-]*)?)$", re.I)
_EMAIL = re.compile(r"^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _printable(text: str) -> str:
    """Characters the renderer refuses get a plain spelling; only what has none (emoji) is dropped, never the whole line."""
    out = []
    for ch in unicodedata.normalize("NFC", text).translate(_SPELLINGS):
        if ch in _KEPT or (ord(ch) <= MAX_CODEPOINT and unicodedata.category(ch) != "Cc"):
            out.append(ch)
        else:
            plain = unicodedata.normalize("NFKD", ch)
            out.append("".join(c for c in plain if ord(c) <= MAX_CODEPOINT and unicodedata.category(c) != "Cc"))
    return "".join(out)


def _e(value: Any) -> str:
    return escape_latex(_printable(fg.text_of(value)))


def _label(key: str) -> str:
    words = [ACRONYMS.get(w, w) for w in key.lower().split("_") if w]
    return " ".join([words[0] if words[0] in ACRONYMS.values() else words[0].capitalize(), *words[1:]]) if words else ""


def _title(key: str) -> str:
    return " ".join(ACRONYMS.get(w, w.capitalize()) for w in key.lower().split("_") if w)


def _link(value: Any) -> str:
    """A clickable link for a plain web or e-mail address; anything else stays escaped text."""
    text = fg.text_of(value)
    if _EMAIL.match(text):
        return f"\\href{{mailto:{text}}}{{{_e(text)}}}"
    m = _URL.match(text)
    if not m:
        return _e(text)
    scheme = "http" if text.lower().startswith("http://") else "https"
    return f"\\href{{{scheme}://{m.group(1)}}}{{{_e(m.group(1).rstrip('/'))}}}"


def _notes(data: dict[str, Any], used: Sequence[str]) -> str:
    """Every value the heading did not print. Free text goes first, other keys keep their name."""
    free = [_e(data.get(k)) for k in fg.TEXT if k not in used]
    named = [f"{_label(k)}: {_link(v)}" for k, v in data.items() if k not in used and k not in fg.TEXT and fg.text_of(v)]
    return "; ".join(p for p in free + named if p)


@dataclass(frozen=True)
class GeneratedCv:
    """The .tex and where its lines come from, so that jhp.cv.fit can leave facts out and name them."""

    tex: str
    sources: dict[str, tuple[int, ...]]  # a bullet, skills or section line -> the ids of the facts printed there
    recency: dict[str, int]  # slot entry id of a job or project -> fact_groups.recency


class _Cv:
    def __init__(self, cards: Sequence[FactCard]) -> None:
        self.cards = cards
        self.groups = fg.group_bullets(cards)
        self.printed: set[str] = set()
        self.sources: dict[str, tuple[int, ...]] = {}
        self.recency: dict[str, int] = {}

    def kind(self, kind: str) -> list[tuple[int, FactCard]]:
        return [(i, c) for i, c in enumerate(self.cards) if c.kind == kind and c.status == "confirmed"]

    def bullets(self, indexes: Sequence[int]) -> list[str]:
        """Escaped texts of confirmed bullets; the same text is printed once."""
        out = []
        for i in indexes:
            text = fg.pick(self.cards[i].data, fg.TEXT)
            key = " ".join(text.casefold().split())
            if self.cards[i].status == "confirmed" and _e(text) and key not in self.printed:
                self.printed.add(key)
                self.source(_item(_e(text)), [self.cards[i]])
                out.append(_e(text))
        return out

    def source(self, line: str, cards: Sequence[FactCard]) -> None:
        self.sources[line] = tuple(dict.fromkeys(c.id for c in cards if c.id is not None))

    def entry(self, index: int, left: Sequence[str], right: Sequence[str], used: Sequence[str]) -> str:
        """`left`/`right`: first and second line. Empty first cells move up, so no line ever starts blank."""
        card = self.cards[index]
        top, *more = [x for x in left if x] or [""]
        dates = _e(fg.date_range(card))
        second, corner = "; ".join(more), "; ".join(x for x in right if x)
        if not second:
            second, corner = corner, ""
        single = "resumePlainEntry" if card.kind == "certification" else "resumeEntry"
        head = f"\\resumeSubheading{{{top}}}{{{dates}}}{{{second}}}{{{corner}}}" if second else f"\\{single}{{{top}}}{{{dates}}}"
        note = _notes(card.data, [*used, *_date_keys(card)])
        if not top and not note:
            return ""
        lines = [head + (f"\\resumeNote{{{note}}}" if note else "")]
        bullets = self.bullets(self.groups.owned.get(index, []))
        if bullets:
            lines += [r"\resumeItemListStart", *map(_item, bullets), r"\resumeItemListEnd"]
        return "\n".join(lines)


def _item(text: str) -> str:
    return f"\\resumeItem{{{text}}}"


def _date_keys(card: FactCard) -> list[str]:
    """The date keys the heading prints: a range hides no separate `date`, and a second date key stays visible as a note."""
    data = card.data
    if fg.pick(data, fg.START) or fg.pick(data, fg.END):
        groups = (fg.START, fg.END)
    else:
        groups = (fg.DATE,)
    return [k for keys in groups for k in [_used(data, keys)] if k]


def _used(data: dict[str, Any], keys: Sequence[str]) -> str:
    return next((k for k in keys if fg.text_of(data.get(k))), "")


def _heading(cv: _Cv, index: int, left: Sequence[Sequence[str]], right: Sequence[Sequence[str]] = ()) -> str:
    data = cv.cards[index].data
    keys = [_used(data, k) for k in left]
    side = [_used(data, k) for k in right]
    corner = [f"{_label(k)}: {_e(data[k])}" if k in fg.GRADE else _e(data[k]) for k in side if k]
    return cv.entry(index, [_e(data[k]) for k in keys if k], corner, [k for k in keys + side if k])


def _experience(cv: _Cv, i: int) -> str:
    return _heading(cv, i, (fg.ROLE, fg.EMPLOYER), (fg.LOCATION,))


def _education(cv: _Cv, i: int) -> str:
    return _heading(cv, i, (fg.SCHOOL, fg.DEGREE), (fg.GRADE, fg.LOCATION))


def _named(cv: _Cv, i: int) -> str:
    return _heading(cv, i, (fg.NAME, ("issuer", "issued_by", "authority")))


ENTRY: dict[str, Callable[[_Cv, int], str]] = {"experience": _experience, "education": _education, "project": _named,
                                               "certification": _named, "award": _named}


def _skill_label(card: FactCard, key: str) -> str:
    """The label as the CV spells it (`ML & Deep Learning:`) when the quote shows it, else made from the key."""
    label = (card.source_quote or "").split(":", 1)[0].strip()
    folded = [w for w in re.split(r"[^a-z0-9]+", label.casefold()) if w not in ("", "and")]
    if ":" in (card.source_quote or "") and folded == [w for w in key.split("_") if w and w != "and"]:
        return label
    return _title(key)


def _skill_lines(cv: _Cv) -> list[tuple[str, list[str], list[FactCard]]]:
    """(label, skills, the facts they come from) per line."""
    lines: list[tuple[str, list[str], list[FactCard]]] = []
    singles: list[str] = []
    single_cards: list[FactCard] = []
    for _, card in cv.kind("skill"):
        data = card.data
        lists = [k for k, v in data.items() if isinstance(v, (list, tuple))]
        name_key = next((k for k in LABEL_KEYS if lists and isinstance(data.get(k), str) and data[k].strip()), None)
        for key, value in data.items():
            items = [fg.text_of(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
            items = [x for x in items if x]
            if key == name_key or not items:
                continue
            if name_key and len(lists) == 1 and key in lists:
                lines.append((fg.text_of(data[name_key]), items, [card]))
            elif key in ITEM_KEYS:
                singles.extend(x for x in items if x not in singles)
                single_cards.append(card)
            else:
                lines.append((_skill_label(card, key), items, [card]))
    return lines + ([("Skills", singles, single_cards)] if singles else [])


def _skills_section(cv: _Cv) -> str:
    rows = []
    for label, items, cards in _skill_lines(cv):
        rows.append(f"\\item \\textbf{{{_e(label)}:}} {', '.join(x for x in map(_e, items) if x)}")
        cv.source(rows[-1], cards)
    if not rows:
        return ""
    return "\n".join([r"\begin{itemize}[leftmargin=0pt, label={}, topsep=0pt, parsep=0pt, itemsep=1pt]", *rows, r"\end{itemize}"])


def _languages_section(cv: _Cv) -> str:
    parts = []
    for _, card in cv.kind("language"):
        first, *rest = [_e(v) for v in card.data.values() if _e(v)] or [""]
        if first:
            parts.append(first + (f" ({', '.join(rest)})" if rest else ""))
    return ", ".join(parts)


def section_line(title: str) -> str:
    return f"\\section*{{{title}}}"


def _section(title: str, body: str) -> str:
    return f"{section_line(title)}\n{body}\n" if body else ""


def _entries(cv: _Cv, kind: str, title: str) -> str:
    entries, cards = [], []
    for i, card in cv.kind(kind):
        text = ENTRY[kind](cv, i)
        if text:
            if kind in _ENTRY_IDS:
                cv.recency[f"{_ENTRY_IDS[kind]}-{len(entries)}"] = fg.recency(card)
            entries.append(text)
            cards += [card, *(cv.cards[b] for b in cv.groups.owned.get(i, []) if cv.cards[b].status == "confirmed")]
    cv.source(section_line(title), cards)
    return "\n".join([r"\resumeSubHeadingListStart", *entries, r"\resumeSubHeadingListEnd"]) if entries else ""


def _header(cv: _Cv, contact: FactCard) -> str:
    data = contact.data
    parts = [_link(data.get(k)) for k in CONTACT_FIELDS[1:]]
    others = [v for k, v in data.items() if k not in CONTACT_FIELDS and k not in SUMMARY_KEYS]
    for _, card in cv.kind("link"):
        web = [v for v in card.data.values() if _URL.match(fg.text_of(v)) or _EMAIL.match(fg.text_of(v))]
        others += web or list(card.data.values())
    parts += [_link(v) for v in others]
    line = " $|$ ".join(dict.fromkeys(p for p in parts if p))
    return f"{{\\centering\n{{\\LARGE \\textbf{{{_e(data.get('name'))}}}}}" + (f"\\\\[3pt]\n{line}" if line else "") + "\\par}\n"


def _additional(cv: _Cv) -> str:
    rows = cv.bullets(cv.groups.loose)
    for _, card in cv.kind("metric"):
        values = [fg.text_of(v) for v in card.data.values() if fg.text_of(v)]
        if values and not all(any(v.casefold() in p for p in cv.printed) for v in values):  # most metrics repeat a bullet
            rows.append(": ".join(_e(v) for v in values))
            cv.source(_item(rows[-1]), [card])
    return "\n".join([r"\resumeItemListStart", *(_item(r) for r in rows if r), r"\resumeItemListEnd"]) if any(rows) else ""


def bootstrap_base_tex(cards: Sequence[FactCard], density: str = STANDARD) -> str:
    return generate_cv(cards, density).tex


def generate_cv(cards: Sequence[FactCard], density: str = STANDARD) -> GeneratedCv:
    """Base .tex from the confirmed facts in `cards`. Pass every fact in stored order: unconfirmed ones are never printed
    but show where a bullet belongs. Raises ValueError when there is no confirmed name to put on the CV."""
    cv = _Cv(cards)
    contact = next((c for _, c in cv.kind("contact") if _e(c.data.get("name"))), None)
    if contact is None:
        raise ValueError("a confirmed contact fact with a name is needed")
    lead = " ".join(cv.bullets(cv.groups.lead))
    summary = " ".join(x for x in (_e(fg.pick(contact.data, SUMMARY_KEYS)), lead) if x)
    order = {k: next((i for i, _ in cv.kind(k)), len(cards)) for k, _ in SECTIONS}
    builders: dict[str, Callable[[_Cv], str]] = {"skill": _skills_section, "language": _languages_section}
    body = _header(cv, contact) + _section("Summary" if len(summary) >= MIN_SUMMARY else "Profile", summary)
    for kind, title in sorted(SECTIONS, key=lambda s: order[s[0]]):  # the order of the user's own CV
        body += _section(title, builders[kind](cv) if kind in builders else _entries(cv, kind, title))
    body += _section("Additional Information", _additional(cv))
    preamble = PREAMBLE
    for name, value in _LAYOUT[density].items():
        preamble = preamble.replace(f"@{name}@", value)
    return GeneratedCv(preamble + "\n\\begin{document}\n" + body + "\n\\end{document}\n", cv.sources, cv.recency)
