"""Score bands and verdicts. Code decides, never the model, and always on the score the user sees: score_5, one decimal,
rounded half up. So 79/100 is shown as 4.0 and is a 4.0 in every rule; 78 is 3.9 everywhere.

Derived from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (lib/score-action.mjs at f71ce045): bands
Strong apply >= 4.5, Apply >= 4.0, Consider >= 3.0, Skip below.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Literal

Band = Literal["strong_apply", "apply", "consider", "skip"]
BAND_FLOORS: tuple[tuple[float, Band], ...] = ((4.5, "strong_apply"), (4.0, "apply"), (3.0, "consider"), (0.0, "skip"))
BAND_VERDICT: dict[str, str] = {"strong_apply": "Strong apply", "apply": "Apply", "consider": "Consider", "skip": "Skip"}
TRIAGE_PASS_MIN = 3.5
TRIAGE_MARGINAL_MIN = 3.0

VERDICT_SKIP_GATE = "Skip (gate)"
VERDICT_SKIP_FLAG = "Skip (flag)"
VERDICT_RESEARCH = "Research first"
VERDICT_REVIEW = "Review"
NOT_AUTO_PREPARED = frozenset({VERDICT_SKIP_GATE, VERDICT_SKIP_FLAG, VERDICT_RESEARCH, VERDICT_REVIEW})


def band_for_fit(fit_100: int) -> Band:
    if not 0 <= fit_100 <= 100:
        raise ValueError("fit_100 must be 0-100")
    shown = score_5(fit_100)
    return next(band for floor, band in BAND_FLOORS if shown >= floor)


def min_fit_for(min_score: float) -> int:
    """The lowest fit_100 whose DISPLAYED score reaches `min_score` (4.0 -> 79); 101 when none does."""
    return next((fit for fit in range(101) if score_5(fit) >= min_score), 101)


def score_5(fit_100: int) -> float:
    """fit/20 to one decimal, half up on the exact value (so 79.5-style ties never round down on binary noise)."""
    tenths = Fraction(fit_100, 20) * 10
    return int(tenths + Fraction(1, 2)) / 10


def verdict_for(band: Band, *, gate_failed: bool = False, hard_flag: bool = False, suspicious: bool = False,
                review: bool = False, low_confidence: bool = False) -> tuple[Band, str]:
    """(effective band, verdict). Vetoes change the verdict, never the number; low confidence cannot be Strong apply."""
    if low_confidence and band == "strong_apply":
        band = "apply"
    if gate_failed:
        return band, VERDICT_SKIP_GATE
    if hard_flag:
        return band, VERDICT_SKIP_FLAG
    if suspicious:
        return band, VERDICT_RESEARCH
    if review:
        return band, VERDICT_REVIEW
    return band, BAND_VERDICT[band]


def triage_verdict(triage_5: float | None) -> Literal["PASS", "MARGINAL", "FAIL"]:
    if triage_5 is None or triage_5 < TRIAGE_MARGINAL_MIN:
        return "FAIL"
    return "PASS" if triage_5 >= TRIAGE_PASS_MIN else "MARGINAL"
