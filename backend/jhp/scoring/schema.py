"""Shared scoring types: quote verification and the response model of GET /api/jobs/{id}/scores."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Literal

from contracts.models import Contract
from pydantic import Field

MIN_QUOTE_CHARS = 8  # a model quote shorter than this never verifies anything (a common word is not evidence)


_TYPOGRAPHY = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2033": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u200a": " ", "\u00ad": None, "\u200b": None, "\u2026": "...",
})
_ELISION = re.compile(r"\.{3,}")


def fold_for_match(text: str) -> str:
    """Whitespace, case, Unicode form and typographic variants (curly quotes, en/em dashes, NBSP, ellipsis, soft
    hyphen) folded to plain ASCII punctuation, so a model that 'prettifies' a quote still verifies it."""
    folded = unicodedata.normalize("NFKC", text or "").translate(_TYPOGRAPHY)
    return re.sub(r"\s+", " ", folded).strip().casefold()


def quote_in(quote: str | None, haystack: str) -> bool:
    """True when `quote` occurs verbatim (after folding) in `haystack`. Fragments separated by an elision (`...` or
    the ellipsis character) must each occur, in order; every fragment must be at least MIN_QUOTE_CHARS long, so a
    short common word never verifies anything."""
    fragments = [f.strip(" ,;:-") for f in _ELISION.split(fold_for_match(quote or ""))]
    fragments = [f for f in fragments if f]
    if not fragments or any(len(f) < MIN_QUOTE_CHARS for f in fragments):
        return False
    folded_haystack = fold_for_match(haystack)
    pos = 0
    for fragment in fragments:
        found = folded_haystack.find(fragment, pos)
        if found == -1:
            return False
        pos = found + len(fragment)
    return True


class JobScoreOut(Contract):
    """One job_scores row as the API returns it (the contract has no row model yet; see the report)."""

    id: int
    job_id: str
    scorer: Literal["rules", "triage", "evaluate", "import_career_ops", "import_ai_job_search"]
    fit_100: int | None
    score_5: float | None
    band: str | None
    verdict: str | None
    confidence: str | None
    gates: dict[str, Any] | None
    risk_flags: list[dict[str, Any]] | None
    legitimacy_tier: str | None
    triage_5: float | None
    weights: dict[str, float] | None
    penalties: int | None
    rubric_version: str | None
    prompt_version: str | None
    profile_version: int | None
    model: str | None
    tokens_in: int | None = Field(None, ge=0)
    tokens_out: int | None = Field(None, ge=0)
    filter_fail: list[str] | None
    created_at: datetime
