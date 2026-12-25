"""The candidate fact sheet: what triage and evaluate may believe about the candidate.

Built in code from CONFIRMED facts only, one id-tagged line per fact, plus the values code computes from them (months
of work, highest degree, leadership). The user confirmed every fact, so the sheet travels in the trusted part of the
prompt; the same values feed the hard checks in requirements.py. Contact details and links are never included.

Unknown is not zero: when an experience entry has no readable dates, still waits for confirmation, or the CV gave no
entries at all (neither jobs nor education), the totals are None and no check may fail on them.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from contracts import tables
from sqlalchemy import Engine, select

from jhp.llm.untrusted import sanitize_trusted

Degree = Literal["bachelor", "master", "phd"]
DEGREE_RANK: dict[str, int] = {"bachelor": 1, "master": 2, "phd": 3}
SHEET_MAX_CHARS = 5600  # about 1,400 tokens
LINE_MAX = 260
BULLET_MAX = 150
MAX_FACTS = 500
# The order in which lines are added until the budget is used up.
KIND_ORDER = ("experience", "education", "skill", "language", "certification", "project", "bullet", "metric", "award")

_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_ISO = re.compile(r"\b((?:19|20)\d{2})[-/](\d{1,2})\b")
_MONTH_FIRST = re.compile(r"\b(\d{1,2})/((?:19|20)\d{2})\b")
_NAMED = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?,?\s{1,3}((?:19|20)\d{2})\b", re.I)
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_NOW = re.compile(r"\b(?:present|current|currently|now|today|ongoing)\b", re.I)
_RANGE = re.compile(r"\s[-\u2013\u2014]\s|[\u2013\u2014]|\bto\b")
_INTERN = re.compile(r"\b(?:intern|interns|internship|trainee|apprentice|working student|co-op)\b", re.I)
_ID_TAG = re.compile(r"\[\s{0,3}F\s{0,3}\d{1,9}\s{0,3}\]", re.I)

_LEAD_TITLE = re.compile(r"\b(?:lead|manager|head|director|chief|cto|vp|supervisor)\b", re.I)
_LEAD_TEXT = re.compile(
    r"\b(?:led|leading|managed|managing|supervised|supervising|headed|mentored|mentoring)\s+(?:[\w-]{1,20}\s+){0,4}"
    r"(?:teams?|engineers?|developers?|scientists?|analysts?|people|reports|interns|staff)\b", re.I)

_DEGREES: tuple[tuple[Degree, re.Pattern[str]], ...] = (
    ("phd", re.compile(r"\b(?:Ph\.?\s?D|D\.?Phil|(?i:doctorate|doctoral|doctor of))\b")),
    ("master", re.compile(r"\b(?:M\.?\s?Sc|M\.?\s?S|M\.?\s?Eng|M\.?\s?Tech|M\.?\s?A|M\.?\s?E|MBA|MPhil|(?i:master'?s?|master\u2019s))\b")),
    ("bachelor", re.compile(r"\b(?:B\.?\s?Sc|B\.?\s?S|B\.?\s?Eng|B\.?\s?Tech|B\.?\s?A|B\.?\s?E|BCA|BBA|(?i:bachelor'?s?|bachelor\u2019s))\b")),
)


@dataclass(frozen=True)
class FactSheet:
    text: str = ""
    ids: frozenset[int] = frozenset()  # the confirmed facts shown in `text`: the only ids a model may cite
    professional_months: int | None = None  # jobs that are not internships, overlaps counted once
    internship_months: int | None = None
    total_months: int | None = None  # both together, overlaps counted once; None when it cannot be known
    highest_degree: Degree | None = None
    leadership_ids: tuple[int, ...] = ()
    leadership_months: int | None = None


def _clean(value: Any, limit: int = LINE_MAX) -> str:
    text = " ".join(sanitize_trusted(str(value)).split())
    text = _ID_TAG.sub("", text).strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _first(data: Mapping[str, Any], *keys: str) -> str:
    return next((str(data[k]) for k in keys if data.get(k) not in (None, "")), "")


def _values(data: Mapping[str, Any]) -> str:
    out: list[str] = []
    for value in data.values():
        out.extend(str(v) for v in value) if isinstance(value, (list, tuple)) else out.append(str(value))
    return ", ".join(v for v in out if v and v != "None")


def _month(text: str, today: date, *, end: bool) -> int | None:
    """Months since year 0 for one date text; a bare year counts from January or to December."""
    if m := _NAMED.search(text):
        return int(m.group(2)) * 12 + _MONTHS[m.group(1).lower()] - 1
    if (m := _ISO.search(text)) and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)) * 12 + int(m.group(2)) - 1
    if (m := _MONTH_FIRST.search(text)) and 1 <= int(m.group(1)) <= 12:
        return int(m.group(2)) * 12 + int(m.group(1)) - 1
    if m := _YEAR.search(text):
        return int(m.group(1)) * 12 + (11 if end else 0)
    return _now(today) if end and _NOW.search(text) else None


def _now(today: date) -> int:
    return today.year * 12 + today.month - 1


def _span(data: Mapping[str, Any], today: date) -> tuple[int, int] | None:
    """(first month, last month), both worked; None when the dates cannot be read. No end date means still there."""
    start, end = _first(data, "start", "start_date", "from"), _first(data, "end", "end_date", "to")
    if not start:
        parts = _RANGE.split(_first(data, "dates", "date", "period", "duration"), maxsplit=1)
        start, end = parts[0], parts[1] if len(parts) > 1 else parts[0]
    first = _month(start, today, end=False)
    last = _month(end, today, end=True) if end else _now(today)
    if first is None or last is None:
        return None
    last = min(last, _now(today))
    return (first, last) if first <= last else None


def _merged_months(spans: Iterable[tuple[int, int]]) -> int:
    total, reached = 0, -1
    for first, last in sorted(spans):
        first = max(first, reached + 1)
        if last >= first:
            total += last - first + 1
            reached = last
    return total


def _label(month: int) -> str:
    return f"{_NAMES[month % 12]} {month // 12}"


def degree_level(text: str) -> Degree | None:
    return next((level for level, pattern in _DEGREES if pattern.search(text)), None)


def _held(data: Mapping[str, Any], today: date) -> bool:
    years = _YEAR.findall(_first(data, "end", "end_date", "year", "graduation", "graduation_date", "dates", "date"))
    return not years or int(years[-1]) <= today.year


def _line(kind: str, data: Mapping[str, Any], span: tuple[int, int] | None) -> str:
    if kind == "experience":
        title, employer = _first(data, "title", "role", "position"), _first(data, "employer", "company", "organization", "organisation")
        when = f", {_label(span[0])} - {_label(span[1])} ({span[1] - span[0] + 1} months)" if span else ", dates not readable"
        return _clean(f"{title} @ {employer}", LINE_MAX - 60) + when
    if kind == "education":
        parts = (_first(data, "degree", "title", "field"), _first(data, "institution", "school", "university"),
                 _first(data, "year", "end", "end_date", "dates"))
        return _clean(", ".join(p for p in parts if p))
    return _clean(_values(data), BULLET_MAX if kind in ("bullet", "metric", "award") else LINE_MAX)


def _summary(sheet: FactSheet) -> str:
    def months(value: int | None) -> str:
        return "not known" if value is None else f"{value} months ({value / 12:.1f} years)"

    lead = ", ".join(f"[F{i}]" for i in sheet.leadership_ids[:6])
    return "\n".join((
        "Candidate fact sheet (confirmed by the candidate; computed values first):",
        f"Total work experience: {months(sheet.total_months)}, of which jobs {months(sheet.professional_months)} "
        f"and internships {months(sheet.internship_months)}",
        f"Highest degree held: {sheet.highest_degree or 'not stated'}",
        f"Leadership or people management: {'stated in ' + lead if lead else 'none stated'}",
    ))


def build_fact_sheet(facts: Iterable[Mapping[str, Any]], today: date) -> FactSheet:
    """`facts`: mappings with id, kind, status and data (a dict), as fact_base holds them."""
    rows = [f for f in facts if f["kind"] in KIND_ORDER]
    confirmed = [f for f in rows if f["status"] == "confirmed"]
    if not confirmed:
        return FactSheet()
    jobs = [f for f in confirmed if f["kind"] == "experience"]
    spans = {f["id"]: _span(f["data"], today) for f in jobs}
    interns = {f["id"] for f in jobs if _INTERN.search(_values(f["data"]))}
    structured = any(f["kind"] in ("experience", "education") for f in confirmed)  # else the CV was not read into entries
    known = structured and all(spans.values()) and not any(f["kind"] == "experience" and f["status"] == "unverified" for f in rows)

    def months(ids: Iterable[int]) -> int | None:
        return _merged_months(s for i in ids if (s := spans[i])) if known else None

    titled = [f["id"] for f in jobs if _LEAD_TITLE.search(_first(f["data"], "title", "role", "position"))]
    told = [f["id"] for f in confirmed if f["kind"] in ("experience", "bullet", "metric") and _LEAD_TEXT.search(_values(f["data"]))]
    degrees = [d for f in confirmed if f["kind"] == "education" and _held(f["data"], today) and (d := degree_level(_values(f["data"])))]
    computed = FactSheet(
        professional_months=months(i for i in spans if i not in interns), internship_months=months(interns), total_months=months(spans),
        highest_degree=max(degrees, key=DEGREE_RANK.__getitem__, default=None),
        leadership_ids=tuple(sorted({*titled, *told})), leadership_months=months(titled))
    text, shown = _summary(computed), []
    for fact in sorted(confirmed, key=lambda f: (KIND_ORDER.index(f["kind"]), f["id"])):
        kind = "internship" if fact["id"] in interns else fact["kind"]
        body = _line(fact["kind"], fact["data"], spans.get(fact["id"]))
        line = f"\n[F{fact['id']}] {kind}: {body}"
        if body and len(text) + len(line) <= SHEET_MAX_CHARS:
            text += line
            shown.append(fact["id"])
    return FactSheet(text, frozenset(shown), computed.professional_months, computed.internship_months, computed.total_months,
                     computed.highest_degree, computed.leadership_ids, computed.leadership_months)


def load_fact_sheet(engine: Engine, today: date) -> FactSheet:
    """Read-only: the sheet for the facts stored now."""
    f = tables.fact_base
    with engine.connect() as conn:
        rows = conn.execute(select(f.c.id, f.c.kind, f.c.status, f.c.data).order_by(f.c.id).limit(MAX_FACTS)).mappings().all()
    parsed = [{**row, "data": json.loads(row["data"])} for row in rows]
    return build_fact_sheet([row for row in parsed if isinstance(row["data"], dict)], today)
