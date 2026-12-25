"""Score caps. The dimension scores are the model's judgement; what a posting calls critical limits them.

* a critical requirement that is not met (or a failed hard check): at most 49, inside the skip band;
* two or more unmet important (`high`) requirements: at most 64;
* a critical requirement nobody could confirm (`unknown`): at most 78, and never high confidence. 78 is shown as 3.9, so
  such a job never qualifies at the default threshold of 4.0 (79 would be shown as 4.0).

Only requirements whose quote occurs in the posting count: an invented requirement costs nothing.
"""
from __future__ import annotations

from collections.abc import Sequence

from contracts.models import Requirement

from jhp.scoring.schema import quote_in

CRITICAL_UNMET_CAP = 49
IMPORTANT_UNMET_CAP = 64
CRITICAL_UNKNOWN_CAP = 78
IMPORTANT_UNMET_MIN = 2


def critical_unknown(requirements: Sequence[Requirement], posting_text: str) -> bool:
    return any(r.importance == "critical" and r.match == "unknown" and quote_in(r.jd_quote, posting_text) for r in requirements)


def score_cap(requirements: Sequence[Requirement], posting_text: str, *, hard_failed: bool) -> int | None:
    """The highest fit_100 these requirements (as verified in code) allow; None when nothing limits it."""
    unmet = [r.importance for r in requirements if r.match == "no" and quote_in(r.jd_quote, posting_text)]
    if hard_failed or "critical" in unmet:
        return CRITICAL_UNMET_CAP
    if unmet.count("high") >= IMPORTANT_UNMET_MIN:
        return IMPORTANT_UNMET_CAP
    return CRITICAL_UNKNOWN_CAP if critical_unknown(requirements, posting_text) else None
