"""Rubric weights and the code-side fit computation. The model never emits a total: it emits per-dimension 0-100
scores, and this module computes fit_100 with exact decimal arithmetic (Fraction), so 79.5 is 80 and never
79.49999999999999.

Derived from ai-job-search (c) Mads Lorentzen, MIT (tools/rank_state.py overall_score at d554e79): weighted sum,
Fraction arithmetic, round half up. Dimensions, default weights and the renormalisation rule are unchanged since rubric_v1.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from contracts.models import DimensionId, Evaluation

# Marks the rules a row was scored under. Raise it when an old score must not be trusted any more: jobs whose latest
# evaluation carries another version are evaluated once more, and none of them is prepared before that.
# v2: the candidate's confirmed facts decide matches, years, degree and score caps.
RUBRIC_VERSION = "rubric_v2"
DIMENSIONS: tuple[str, ...] = ("skills_match", "experience_level", "culture_behavioral", "career_direction", "compensation")
DEFAULT_WEIGHTS: dict[str, Fraction] = {
    "skills_match": Fraction(26),
    "experience_level": Fraction(21),
    "culture_behavioral": Fraction(13),
    "career_direction": Fraction(25),
    "compensation": Fraction(15),
}
SOFT_FLAG_PENALTY = 10  # fit points per soft red flag (= the upstream's -0.5 on the 5-point scale)
MAX_PENALTY = 30
INFORMATION_ONLY_FLAGS = frozenset({"comp_not_disclosed"})  # shown to the user, never a penalty: most postings omit pay
UNKNOWN_EVIDENCE_CAP = 60  # a dimension the posting gives no evidence for earns no credit above this


class ScoreInputError(ValueError):
    """A dimension score the maths cannot use (missing, non-numeric, out of range, duplicated)."""


def round_half_up(value: Fraction) -> int:
    return int(value + Fraction(1, 2)) if value >= 0 else -int(-value + Fraction(1, 2))


def resolve_weights(profile_weights: Mapping[DimensionId, float] | None = None) -> dict[str, Fraction]:
    """The user's rubric weights when set (any positive scale), else the defaults. Decimal-exact via str()."""
    if not profile_weights:
        return dict(DEFAULT_WEIGHTS)
    weights = dict(DEFAULT_WEIGHTS)
    for key, value in profile_weights.items():
        if key not in DEFAULT_WEIGHTS:
            raise ScoreInputError(f"unknown dimension {key!r}")
        if isinstance(value, bool) or not math.isfinite(value) or value < 0:
            raise ScoreInputError(f"weight for {key} must be a non-negative number")
        weights[key] = Fraction(str(value))
    if sum(weights.values()) <= 0:
        raise ScoreInputError("weights must not all be zero")
    return weights


def comp_is_known(evaluation: Evaluation, levels: Mapping[str, str] | None = None) -> bool:
    """Compensation counts only when the posting advertises pay AND the compensation score has verified evidence.

    `levels` are the code-computed evidence levels (evaluate.verify_dimensions); the model's own claim is not used.
    """
    advertised = evaluation.posting.advertised_comp
    stated = advertised is not None and (advertised.min is not None or advertised.max is not None)
    if levels is None:
        dim = next((d for d in evaluation.dimensions if d.id == "compensation"), None)
        level = dim.evidence_level if dim else "unknown"
    else:
        level = levels.get("compensation", "unknown")
    return stated and level != "unknown"


@dataclass(frozen=True)
class FitResult:
    raw: Fraction  # weighted mean before penalties
    fit_100: int
    penalties: int
    weights_used: dict[str, float]  # renormalised to sum 100 over the dimensions that counted
    dropped: tuple[str, ...]


def effective_score(score: int, evidence_level: str) -> int:
    return min(score, UNKNOWN_EVIDENCE_CAP) if evidence_level == "unknown" else score


def compute_fit(scores: Mapping[str, tuple[int, str]], weights: Mapping[str, Fraction], *, drop: frozenset[str] = frozenset(),
                soft_flags: int = 0) -> FitResult:
    """scores: dimension -> (score_0_100, evidence_level). Dimensions in `drop` (and those missing) are left out and
    the remaining weights renormalise, so the result degrades to the ai-job-search baseline."""
    total = Fraction(0)
    weight_sum = Fraction(0)
    used: dict[str, Fraction] = {}
    dropped: list[str] = []
    for dim in DIMENSIONS:
        if dim in drop or dim not in scores or weights.get(dim, 0) == 0:
            dropped.append(dim)
            continue
        value, evidence = scores[dim]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise ScoreInputError(f"score for {dim} must be an integer 0-100")
        total += Fraction(effective_score(value, evidence)) * weights[dim]
        weight_sum += weights[dim]
        used[dim] = weights[dim]
    if weight_sum == 0:
        raise ScoreInputError("no scoreable dimension")
    raw = total / weight_sum
    penalties = min(MAX_PENALTY, max(0, soft_flags) * SOFT_FLAG_PENALTY)
    fit = max(0, min(100, round_half_up(raw) - penalties))
    normalised = {d: float(w / weight_sum * 100) for d, w in used.items()}
    return FitResult(raw, fit, penalties, normalised, tuple(dropped))
