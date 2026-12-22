"""Shared scoring types: quote verification and the response model of GET /api/jobs/{id}/scores."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Literal

from contracts.models import Contract
from pydantic import Field

MIN_QUOTE_CHARS = 8  # a model quote shorter than this never verifies anything (a common word is not evidence)


def fold_for_match(text: str) -> str:
    """Whitespace/case/Unicode-form folding used to compare a model quote with the text it claims to quote."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip().casefold()


def quote_in(quote: str | None, haystack: str) -> bool:
    """True when `quote` appears verbatim (after folding) in `haystack`. Empty or tiny quotes never verify."""
    folded = fold_for_match(quote or "")
    return len(folded) >= MIN_QUOTE_CHARS and folded in fold_for_match(haystack)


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
