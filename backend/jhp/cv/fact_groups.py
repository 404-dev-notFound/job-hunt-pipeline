"""How confirmed facts belong together: key spellings, which entry owns a bullet, dates and months of experience.

A parsed CV gives flat facts in source order, and the model picks the data keys (`role` or `title`, `start_date` or
`start`). Bullets rarely name their employer: the parser must quote them word for word, so their entry is known only
from their position. A bullet that names an entry goes there; any other bullet belongs to the closest entry above it.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from contracts.models import FactCard

ROLE = ("role", "title", "position", "job_title")
EMPLOYER = ("employer", "company", "organization", "organisation")
SCHOOL = ("institution", "school", "university", "college")
DEGREE = ("degree", "qualification", "program", "programme")
GRADE = ("cgpa", "gpa", "grade")
LOCATION = ("location", "city")
NAME = ("name", "title")
START = ("start_date", "start", "from")
END = ("end_date", "end", "to")
DATE = ("date", "dates", "year", "period", "duration", "graduation_date", "graduation_year")
TEXT = ("text", "description", "summary")
OWNER_NAMES: dict[str, tuple[tuple[str, ...], ...]] = {
    "experience": (EMPLOYER, ROLE), "education": (SCHOOL, DEGREE), "project": (NAME,), "certification": (NAME,), "award": (NAME,),
}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
ONGOING = 10**6
_MONTH_NAMES = [m.lower() for m in MONTHS]
_ISO = re.compile(r"^(\d{4})-(\d{2})(?:-\d{2})?$")
_MONTH_YEAR = re.compile(r"\b(" + "|".join(m.lower() for m in MONTHS) + r")[a-z]*\.?\s+((?:19|20)\d{2})\b")


def text_of(value: Any) -> str:
    """One line of plain text; lists are joined with commas, None and booleans are empty."""
    if isinstance(value, (list, tuple)):
        return ", ".join(t for t in map(text_of, value) if t)
    return "" if value is None or isinstance(value, bool) else " ".join(str(value).split())


def pick(data: dict[str, Any], keys: Iterable[str]) -> str:
    return next((text for k in keys if (text := text_of(data.get(k)))), "")


def fmt_date(value: Any) -> str:
    text = text_of(value)
    m = _ISO.match(text)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}"
    return text.replace("\u2013", "-").replace("\u2014", "-")


def date_range(card: FactCard) -> str:
    """'Jun 2026 - Nov 2026'. 'Present' only for a job whose end date is given as empty, never when the CV says nothing."""
    data = card.data
    start, end = fmt_date(pick(data, START)), fmt_date(pick(data, END))
    if start and not end and card.kind == "experience" and any(k in data for k in END):
        end = "Present"
    return " - ".join(d for d in (start, end) if d) or fmt_date(pick(data, DATE))


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def owner_names(card: FactCard) -> list[str]:
    return [name for keys in OWNER_NAMES.get(card.kind, ()) if (name := pick(card.data, keys))]


def _named_entry(card: FactCard) -> set[str]:
    """What a bullet itself says it belongs to: its employer/name, or the segments of its `role | employer` entry."""
    given = [pick(card.data, EMPLOYER), text_of(card.data.get("name")), *text_of(card.data.get("entry")).split("|")]
    return {_norm(g) for g in given} - {""}


@dataclass(frozen=True)
class Groups:
    """Indexes into the card sequence: bullets per entry, bullets above every entry, and bullets of no known entry."""

    owned: dict[int, list[int]] = field(default_factory=dict)
    lead: list[int] = field(default_factory=list)
    loose: list[int] = field(default_factory=list)


def group_bullets(cards: Sequence[FactCard]) -> Groups:
    """`cards` must be ALL facts in stored order, not only the confirmed ones: a bullet below a removed job belongs to
    that job, so it must not move to the confirmed job above it."""
    groups = Groups()
    above: int | None = None
    seen_section = False
    owners = [i for i, c in enumerate(cards) if c.kind in OWNER_NAMES]
    for i, card in enumerate(cards):
        if card.kind in OWNER_NAMES:
            above, seen_section = i, True
        elif card.kind in ("skill", "language"):
            above, seen_section = None, True
        elif card.kind == "bullet":
            _place(cards, i, owners, above, groups.loose if seen_section else groups.lead, groups.owned)
    return groups


def _place(cards: Sequence[FactCard], i: int, owners: list[int], above: int | None, rest: list[int], owned: dict[int, list[int]]) -> None:
    named = _named_entry(cards[i])
    if not named:
        (rest if above is None else owned.setdefault(above, [])).append(i)
        return
    scores = {o: len(named & {_norm(n) for n in owner_names(cards[o])}) for o in owners}
    best = max(scores.values(), default=0)
    if not best:
        rest.append(i)
        return
    matches = [o for o in owners if scores[o] == best]
    target = next((o for o in reversed(matches) if o < i), matches[0])
    owned.setdefault(target, []).append(i)


def with_entries(cards: Sequence[FactCard]) -> list[FactCard]:
    """The confirmed cards, with `entry` filled in on bullets known only by position. The fact gate reads it: without
    it, an achievement of one employer could be cited under another."""
    owner_of = {b: o for o, bullets in group_bullets(cards).owned.items() for b in bullets}
    out = []
    for i, card in enumerate(cards):
        if card.status != "confirmed":
            continue
        names = owner_names(cards[owner_of[i]]) if i in owner_of and not _named_entry(card) else []
        out.append(card.model_copy(update={"data": {**card.data, "entry": names[0]}}) if names else card)
    return out


def _month_index(text: str) -> int | None:
    m = _MONTH_YEAR.search(fmt_date(text).lower())
    return int(m.group(2)) * 12 + _MONTH_NAMES.index(m.group(1)) if m else None


def recency(card: FactCard) -> int:
    """When a job or project ended, as a month number that only serves to compare entries: unreadable dates count as oldest."""
    data = card.data
    end = pick(data, END)
    ongoing = card.kind == "experience" and not end and pick(data, START) and any(k in data for k in END)
    text = fmt_date(end or pick(data, DATE) or pick(data, START)).lower()
    if ongoing or re.search(r"\b(?:present|current|now|today|ongoing)\b", text):
        return ONGOING
    months = [int(m.group(2)) * 12 + _MONTH_NAMES.index(m.group(1)) for m in _MONTH_YEAR.finditer(text)]
    return max(months, default=max((int(y) * 12 for y in re.findall(r"\b(?:19|20)\d{2}\b", text)), default=-1))


def experience_months(cards: Iterable[FactCard]) -> int | None:
    """Months covered by the confirmed jobs (overlaps count once). None when any job has dates that cannot be read."""
    covered: set[int] = set()
    for card in cards:
        if card.kind != "experience" or card.status != "confirmed":
            continue
        start, end = _month_index(pick(card.data, START)), _month_index(pick(card.data, END))
        if start is None or end is None or not 0 <= end - start < 720:
            return None
        covered.update(range(start, end + 1))
    return len(covered)
