"""Hard checks in code: the years, degree and leadership a posting states against the candidate's confirmed facts.

A model reads "10-12 years" and answers "matches" when it wants to; subtraction does not. Only what the posting says
counts, one sentence at a time, and only against values the fact sheet really knows:

* years: the lower end of a stated range is compared with ALL confirmed work, internships included. More than
  TOLERANCE_MONTHS short is a FAIL, FLAG_MONTHS or more short is a FLAG, less is a PASS;
* degree: the lowest level the sentence accepts ("Ph.D. or M.Sc." is a master). Below it is a FAIL;
* leadership years: only confirmed facts that state leadership count;
* a FAIL needs a requirement. Preferred wording, "or equivalent experience" and a plain mention only FLAG;
* what is not stated, or not known about the candidate, never fails.

Every pattern is bounded (no open-ended repeat next to another), so a hostile posting costs linear time.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from contracts.models import Requirement

from jhp.scoring.factsheet import DEGREE_RANK, Degree, FactSheet
from jhp.scoring.schema import fold_for_match, quote_in

TOLERANCE_MONTHS = 24
FLAG_MONTHS = 12
QUOTE_MAX = 400  # contracts.models.Gate.quote
MAX_YEARS = 30  # "50 years of experience" is about the company

Kind = Literal["experience", "leadership", "education"]
Strength = Literal["required", "stated", "preferred"]
Verdict = Literal["PASS", "FLAG", "FAIL"]
_RANK: dict[str, int] = {"PASS": 0, "FLAG": 1, "FAIL": 2}

_SENTENCE_END = re.compile(r"[\r\n\u2022]+|(?<=[.!?;])\s+(?=[^a-z\s])")
_WORDS = {w: i for i, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
                                      "twelve", "thirteen", "fourteen", "fifteen"), 1)}
_N = r"(?:\d{1,2}|" + "|".join(_WORDS) + ")"
_YEARS = re.compile(rf"(?<![\d.,\w])({_N})\s?(?:\(\d{{1,2}}\)\s?)?\+?\s?(?:(?:-|to|or)\s?{_N}\s?\+?\s?)?(?:years?|yrs?)\b")
_NOT_A_MINIMUM = re.compile(r"(?:up to|less than|fewer than|under|maximum(?: of)?|within|past|last|next|every|for the)\s{1,2}$")
_NOT_EXPERIENCE = re.compile(r"^'?\s?(?:old\b|of age\b|contract\b|fixed|ago\b|visa\b|warranty\b|plan\b|roadmap\b)")
_ALTERNATIVE = re.compile(r"\bor\b[^,;]{0,40}$")  # directly before a second number: "5 years, or 3 years with a master's"
_EXPERIENCE = re.compile(r"\b(?:experience|experienced|expertise|background|track record)\b")
_COMPANY = re.compile(r"\b(?:we|our|us|founded|established|company|combined|clients|customers)\b")
_MUST = re.compile(r"\b(?:minimum|min|at least|must|required?|requires|requirement|essential|mandatory)\b")
_PREFERRED = re.compile(r"\b(?:preferred|nice to have|nice-to-have|a plus|bonus|desirable|desired|advantage|advantageous|optional)\b")
_PREFERABLY = re.compile(r"\b(?:preferably|ideally)\b")
_LEADS_NEXT = re.compile(
    r"^'?\s?(?:of\s)?(?:experience\s)?(?:(?!and\b|with\b|including\b)[\w/&-]{1,20}\s){0,3}"
    r"(?:leading|managing|supervising|leadership|people management|team management|(?:team|technical|tech) lead|lead engineer|principal engineer)\b")
_LEADS_TEAM = re.compile(
    r"\b(?:managing|leading|supervising)\s(?:a\s|an\s|and\s|the\s)?(?:[\w-]{1,20}\s){0,3}teams?\b|\bpeople management experience\b|\bteam lead(?:ership)? experience\b")
_HEADING_PREFERRED = re.compile(r"\b(?:preferred|nice to have|nice-to-have|bonus|desirable|plus|optional)\b")
_HEADING_REQUIRED = re.compile(
    r"\b(?:requirements?|required|qualifications?|must have|must-have|what you need|what you bring|what you'll bring|about you|who you are|"
    r"you have|your profile|education|experience|skills)\b")
HEADING_MAX = 60

# Degree names. Abbreviations that are also words or products (MS Office, BE, ME) count only next to degree wording.
_NEXT = r"(?=\s?[/,)]|\s(?:in|or|and|degree|of|with)\b)"
_DEGREE_NAMES: tuple[tuple[Degree, re.Pattern[str]], ...] = (
    ("phd", re.compile(r"\b(?:Ph\.?\s?D|PHD|phd|D\.?Phil|(?i:doctorate|doctoral))\b")),
    ("master", re.compile(rf"\b(?:M\.?\s?Sc|MSC|MBA|MPhil|M\.?Tech|M\.?Eng|M\.S\.|(?:MS|MA|ME){_NEXT}|(?i:master's|masters')"
                          rf"|(?i:masters?)(?=\s?/|\s(?i:degree|of|in|or|level)\b))\b")),
    ("bachelor", re.compile(rf"\b(?:B\.?\s?Sc|BSC|BCA|BBA|B\.?Tech|B\.?Eng|B\.S\.|B\.E\.|(?:BS|BA|BE){_NEXT}|(?i:bachelor'?s?|undergraduate degree))")),
)
_EQUIVALENT = re.compile(
    r"\bor\s(?:an?\s)?(?:equivalent|comparable|commensurate|relevant|related|practical|proven|professional|significant)\s(?:[\w-]{1,20}\s){0,4}experience\b|"
    r"\bor\sequivalent\b(?!\s(?:degree|field|discipline|qualification))|\bequivalent\s(?:practical\s|work\s|industry\s|professional\s)?experience\b|"
    r"\bexperience in lieu\b|\bor\s(?:at least\s)?\d{1,2}\+?\s(?:years|yrs)\b")


@dataclass(frozen=True)
class Stated:
    """One thing the posting asks for."""

    kind: Kind
    quote: str
    strength: Strength
    years: int | None = None
    degree: Degree | None = None


@dataclass(frozen=True)
class Check:
    kind: Kind
    verdict: Verdict
    note: str
    quote: str


@dataclass(frozen=True)
class _Sentence:
    text: str
    section: Strength


def _number(text: str) -> int:
    return _WORDS[text] if text in _WORDS else int(text)


def _sentences(posting_text: str) -> list[_Sentence]:
    """The posting's sentences, each with the kind of section it stands in (a short line without digits is a heading)."""
    out: list[_Sentence] = []
    section: Strength = "stated"
    for raw in _SENTENCE_END.split(posting_text):
        text = raw.strip()
        if not text:
            continue
        folded = fold_for_match(text)
        if len(folded) <= HEADING_MAX and not re.search(r"\d", folded) and not _degrees(text):
            if _HEADING_PREFERRED.search(folded):
                section = "preferred"
            elif _HEADING_REQUIRED.search(folded) and (text.endswith(":") or len(folded.split()) <= 5):
                section = "required"
            elif text.endswith(":"):
                section = "stated"
        out.append(_Sentence(text, section))
    return out


def _window(text: str, needle_at: float) -> str:
    """At most QUOTE_MAX characters of `text` around a position given as a fraction of its length."""
    if len(text) <= QUOTE_MAX:
        return text
    start = max(0, min(len(text) - QUOTE_MAX, int(len(text) * needle_at) - QUOTE_MAX // 2))
    return text[start:start + QUOTE_MAX].strip()


def _strength(folded: str, at: int, section: Strength) -> Strength:
    before = folded[:at]
    if section == "preferred" or _PREFERABLY.search(before) or (_PREFERRED.search(folded) and not _MUST.search(before)):
        return "preferred"
    return "required" if section == "required" or _MUST.search(folded) else "stated"


def _degrees(text: str) -> list[tuple[Degree, int]]:
    plain = text.replace("\u2019", "'")
    return [(level, m.start()) for level, pattern in _DEGREE_NAMES if (m := pattern.search(plain))]


def _years_in(text: str, section: Strength, *, asked: bool) -> list[Stated]:
    folded = fold_for_match(text)
    if not asked and (not _EXPERIENCE.search(folded) and section != "required" or _COMPANY.search(folded) and not _MUST.search(folded)):
        return []
    found: list[tuple[int, int, Stated]] = []
    for m in _YEARS.finditer(folded):
        years, rest = _number(m.group(1)), folded[m.end():m.end() + 120]
        if not 0 < years <= MAX_YEARS or _NOT_A_MINIMUM.search(folded[max(0, m.start() - 20):m.start()]) or _NOT_EXPERIENCE.search(rest):
            continue
        quote, strength = _window(text, m.start() / len(folded)), _strength(folded, m.start(), section)
        kind: Kind = "leadership" if _LEADS_NEXT.search(rest) else "experience"
        found.append((m.start(), m.end(), Stated(kind, quote, strength, years=years)))
    totals = [f for f in found if f[2].kind == "experience"]
    if len(totals) > 1 and _ALTERNATIVE.search(folded[totals[0][1]:totals[-1][0]]):
        lowest = min((f[2] for f in totals), key=lambda s: s.years or 0)
        return [replace(lowest, strength="preferred"), *(f[2] for f in found if f[2].kind != "experience")]
    return [f[2] for f in found]


def _degree_in(text: str, section: Strength, *, asked: bool) -> list[Stated]:
    named = _degrees(text)
    folded = fold_for_match(text)
    if not named or (not asked and _COMPANY.search(folded) and not _MUST.search(folded)):
        return []
    level, at = min(named, key=lambda item: DEGREE_RANK[item[0]])
    strength = "preferred" if _EQUIVALENT.search(folded) else _strength(folded, min(at, len(folded)), section)
    return [Stated("education", _window(text, at / len(text)), strength, degree=level)]


def stated_in(text: str, section: Strength = "stated", *, asked: bool = False) -> list[Stated]:
    """What one sentence asks for. `asked`: the sentence is known to be a requirement (a model picked it as one)."""
    out = [*_years_in(text, section, asked=asked), *_degree_in(text, section, asked=asked)]
    if not any(s.kind == "leadership" for s in out) and _LEADS_TEAM.search(fold_for_match(text)) and (asked or section == "required"):
        out.append(Stated("leadership", _window(text, 0.0), "stated"))
    return out


def scan_posting(posting_text: str) -> list[Stated]:
    return [stated for s in _sentences(posting_text) for stated in stated_in(s.text, s.section)]


def _against_months(stated: Stated, have: int | None, what: str) -> Check:
    asked = f"the posting asks for {stated.years}+ years of {what}"
    if have is None:
        return Check(stated.kind, "FLAG", f"{asked}; the confirmed facts do not say how much there is", stated.quote)
    short = (stated.years or 0) * 12 - have
    note = f"{asked}; the confirmed facts show {have / 12:.1f}"
    if short > TOLERANCE_MONTHS and stated.strength == "required":
        return Check(stated.kind, "FAIL", note, stated.quote)
    return Check(stated.kind, "FLAG" if short >= FLAG_MONTHS else "PASS", note, stated.quote)


def check(stated: Stated, sheet: FactSheet) -> Check:
    if stated.kind == "experience":
        return _against_months(stated, sheet.total_months, "experience")
    if stated.kind == "leadership":
        if stated.years is None:
            told = "a confirmed fact states leadership" if sheet.leadership_ids else "no confirmed fact states leadership"
            return Check("leadership", "PASS" if sheet.leadership_ids else "FLAG", f"the posting asks for leading a team; {told}", stated.quote)
        have = sheet.leadership_months
        if sheet.leadership_ids and not have or sheet.total_months is None:
            have = None  # leadership is stated without dates
        return _against_months(stated, have, "leadership")
    asked = {"phd": "a PhD", "master": "a master's degree", "bachelor": "a bachelor's degree"}[stated.degree or "bachelor"]
    if sheet.highest_degree is None:
        return Check("education", "FLAG", f"the posting asks for {asked}; the confirmed facts name no degree", stated.quote)
    note = f"the posting asks for {asked}; the highest confirmed degree is a {sheet.highest_degree}"
    if DEGREE_RANK[sheet.highest_degree] >= DEGREE_RANK[stated.degree or "bachelor"]:
        return Check("education", "PASS", note, stated.quote)
    return Check("education", "FAIL" if stated.strength == "required" else "FLAG", note, stated.quote)


def worst(checks: Iterable[Check]) -> Check | None:
    """The most severe one; the total years before leadership when both are equally bad."""
    return max(checks, key=lambda c: (_RANK[c.verdict], c.kind != "leadership"), default=None)


def _asked_by(req: Requirement, sentences: Sequence[_Sentence]) -> list[Stated]:
    """What a model-picked requirement states, read from its quote. The sentence around the quote decides whether it is
    only preferred, so a quote cut short ("Master's degree" out of "Master's degree preferred") cannot harden it."""
    around = next((s for s in sentences if quote_in(req.jd_quote, s.text)), None)
    out = []
    for stated in stated_in(req.jd_quote, "stated", asked=True):
        same = [s for s in stated_in(around.text, around.section, asked=True) if s.kind == stated.kind] if around else []
        if any(s.strength == "preferred" for s in (stated, *same)):
            strength: Strength = "preferred"
        else:
            strength = "required" if req.importance in ("critical", "high") and req.evidence_tier != "inferred" else stated.strength
        out.append(replace(stated, strength=strength))
    return out


@dataclass(frozen=True)
class HardChecks:
    by_requirement: tuple[Check | None, ...] = ()  # aligned with the evaluation's requirements
    experience: Check | None = None  # years and leadership; None when the posting states nothing
    education: Check | None = None

    @property
    def failed(self) -> tuple[Check, ...]:
        return tuple(c for c in (self.experience, self.education) if c is not None and c.verdict == "FAIL")


def run_hard_checks(requirements: Sequence[Requirement], posting_text: str, sheet: FactSheet) -> HardChecks:
    sentences = _sentences(posting_text)
    per_req = tuple(
        tuple(check(s, sheet) for s in _asked_by(req, sentences)) if quote_in(req.jd_quote, posting_text) else () for req in requirements)
    scanned = [check(stated, sheet) for s in sentences for stated in stated_in(s.text, s.section)]
    every = [c for checks in per_req for c in checks] + scanned
    return HardChecks(tuple(worst(checks) for checks in per_req), worst(c for c in every if c.kind != "education"),
                      worst(c for c in every if c.kind == "education"))
