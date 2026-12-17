"""Triage maths: the LLM emits four 1-5 sub-scores and soft flags, code computes triage_5.

Derived from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (modes/triage.md at f71ce045): weights
0.35 archetype, 0.25 comp, 0.25 location, 0.15 CV match; an unknown term is left out and the others rescale;
-0.5 per soft red flag; a hard disqualifier caps the score at 2.5; rounded to 0.1.
"""
from __future__ import annotations

from fractions import Fraction

from contracts.models import TriageOutput

TRIAGE_WEIGHTS: dict[str, Fraction] = {
    "archetype_fit": Fraction(35, 100),
    "comp_fit": Fraction(25, 100),
    "location_fit": Fraction(25, 100),
    "cv_match": Fraction(15, 100),
}
SOFT_FLAG_ADJUSTMENT = Fraction(1, 2)
DQ_CAP = Fraction(5, 2)


def compute_triage_5(out: TriageOutput) -> float:
    """0.0-5.0, one decimal. With no usable sub-score the result is 0.0 (nothing to go on is a fail)."""
    parts = {name: getattr(out, name) for name in TRIAGE_WEIGHTS if getattr(out, name) is not None}
    if not parts:
        return 0.0
    weight_sum = sum(TRIAGE_WEIGHTS[n] for n in parts)
    base = sum(Fraction(v) * TRIAGE_WEIGHTS[n] for n, v in parts.items()) / weight_sum
    score = base - SOFT_FLAG_ADJUSTMENT * len(out.soft_flags)
    if out.hard_dq is not None:
        score = min(score, DQ_CAP)
    score = max(Fraction(0), min(Fraction(5), score))
    return int(score * 10 + Fraction(1, 2)) / 10
