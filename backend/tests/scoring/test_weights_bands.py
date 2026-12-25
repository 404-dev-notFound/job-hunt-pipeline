from fractions import Fraction

import pytest
from contracts.models import Evaluation, TriageOutput
from jhp.scoring.bands import (
    VERDICT_REVIEW,
    VERDICT_RESEARCH,
    VERDICT_SKIP_FLAG,
    VERDICT_SKIP_GATE,
    band_for_fit,
    min_fit_for,
    score_5,
    triage_verdict,
    verdict_for,
)
from jhp.scoring.triage import compute_triage_5
from jhp.scoring.weights import (
    DEFAULT_WEIGHTS,
    ScoreInputError,
    comp_is_known,
    compute_fit,
    resolve_weights,
    round_half_up,
)

FULL = {d: (80, "supported") for d in DEFAULT_WEIGHTS}


def test_the_lowest_fit_shown_as_4_0_is_79():
    assert min_fit_for(4.0) == 79 and score_5(79) == score_5(80) == 4.0 and score_5(78) == 3.9


@pytest.mark.parametrize(
    ("fit", "band"),
    [(0, "skip"), (58, "skip"), (59, "consider"), (60, "consider"), (78, "consider"), (79, "apply"), (80, "apply"), (88, "apply"),
     (89, "strong_apply"), (90, "strong_apply"), (100, "strong_apply")],
)
def test_band_edges(fit, band):
    assert band_for_fit(fit) == band


def test_the_band_always_agrees_with_the_displayed_score():
    floors = {"strong_apply": 4.5, "apply": 4.0, "consider": 3.0, "skip": 0.0}
    for fit in range(101):
        assert band_for_fit(fit) == next(b for b, floor in floors.items() if score_5(fit) >= floor)


def test_band_rejects_out_of_range():
    for bad in (-1, 101):
        with pytest.raises(ValueError):
            band_for_fit(bad)


@pytest.mark.parametrize(("fit", "five"), [(100, 5.0), (90, 4.5), (80, 4.0), (79, 4.0), (78, 3.9), (60, 3.0), (59, 3.0), (0, 0.0)])
def test_score_5_is_half_up_on_one_decimal(fit, five):
    assert score_5(fit) == five


def test_79_5_rounds_up_exactly():
    # 59.5 style ties are where binary floats drop a point; Fractions do not.
    assert round_half_up(Fraction("79.5")) == 80
    scores = {"skills_match": (79, "supported"), "experience_level": (80, "supported")}
    weights = {"skills_match": Fraction(1), "experience_level": Fraction(1), "culture_behavioral": 0, "career_direction": 0, "compensation": 0}
    assert compute_fit(scores, weights).fit_100 == 80


def test_default_weights_sum_to_100():
    assert sum(DEFAULT_WEIGHTS.values()) == 100


def test_all_80_scores_give_80():
    assert compute_fit(FULL, DEFAULT_WEIGHTS).fit_100 == 80


def test_renormalise_missing_comp():
    result = compute_fit(FULL, DEFAULT_WEIGHTS, drop=frozenset({"compensation"}))
    assert result.fit_100 == 80 and "compensation" in result.dropped
    assert sum(result.weights_used.values()) == pytest.approx(100)
    # 26/21/13/25 renormalised is close to the ai-job-search 30/25/15/30 baseline
    assert result.weights_used["skills_match"] == pytest.approx(30.588, abs=0.01)
    assert "compensation" not in result.weights_used


def test_unknown_evidence_is_capped_not_rewarded():
    scores = dict(FULL, culture_behavioral=(95, "unknown"))
    capped = compute_fit(scores, DEFAULT_WEIGHTS).fit_100
    assert capped < compute_fit(dict(FULL, culture_behavioral=(95, "supported")), DEFAULT_WEIGHTS).fit_100


def test_soft_flags_cost_ten_points_each_capped_at_30():
    base = compute_fit(FULL, DEFAULT_WEIGHTS)
    assert compute_fit(FULL, DEFAULT_WEIGHTS, soft_flags=1).fit_100 == base.fit_100 - 10
    capped = compute_fit(FULL, DEFAULT_WEIGHTS, soft_flags=9)
    assert capped.penalties == 30 and capped.fit_100 == 50


def test_fit_is_clamped():
    assert compute_fit({d: (10, "supported") for d in DEFAULT_WEIGHTS}, DEFAULT_WEIGHTS, soft_flags=3).fit_100 == 0


@pytest.mark.parametrize("bad", [True, "80", 80.5, -1, 101, None])
def test_bad_dimension_scores_are_rejected(bad):
    with pytest.raises(ScoreInputError):
        compute_fit(dict(FULL, skills_match=(bad, "supported")), DEFAULT_WEIGHTS)


def test_no_scoreable_dimension_is_an_error():
    with pytest.raises(ScoreInputError):
        compute_fit({}, DEFAULT_WEIGHTS)


def test_profile_weights_override_and_validate():
    weights = resolve_weights({"skills_match": 50, "compensation": 0})
    assert weights["skills_match"] == 50 and weights["compensation"] == 0
    with pytest.raises(ScoreInputError):
        resolve_weights({"skills_match": -1})
    with pytest.raises(ScoreInputError):
        resolve_weights({"bogus": 1})
    assert resolve_weights(None) == DEFAULT_WEIGHTS


def test_the_total_is_never_taken_from_the_model():
    # Evaluation has no fit/total field and forbids extras, so a model cannot smuggle one in.
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "evaluation.json").read_text())
    for field in ("fit_100", "score_5", "total", "overall_score", "band"):
        with pytest.raises(ValueError):
            Evaluation.model_validate({**data, field: 100})


def test_comp_is_known_needs_advertised_pay_and_evidence():
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "evaluation.json").read_text())
    assert comp_is_known(Evaluation.model_validate(data))
    data["posting"]["advertised_comp"] = None
    assert not comp_is_known(Evaluation.model_validate(data))


@pytest.mark.parametrize(
    ("kwargs", "verdict"),
    [
        ({}, "Apply"),
        ({"gate_failed": True}, VERDICT_SKIP_GATE),
        ({"hard_flag": True}, VERDICT_SKIP_FLAG),
        ({"suspicious": True}, VERDICT_RESEARCH),
        ({"review": True}, VERDICT_REVIEW),
        ({"gate_failed": True, "suspicious": True}, VERDICT_SKIP_GATE),
    ],
)
def test_verdict_vetoes_change_the_verdict_not_the_band(kwargs, verdict):
    band, text = verdict_for("apply", **kwargs)
    assert band == "apply" and text == verdict


def test_low_confidence_cannot_be_strong_apply():
    assert verdict_for("strong_apply", low_confidence=True) == ("apply", "Apply")
    assert verdict_for("strong_apply") == ("strong_apply", "Strong apply")


def triage(**kw):
    base = dict(archetype_fit=4, comp_fit=4, location_fit=4, cv_match=4, soft_flags=[], hard_dq=None, reason="r")
    return TriageOutput(**{**base, **kw})


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, 4.0),
        ({"archetype_fit": 5, "comp_fit": 3, "location_fit": 5, "cv_match": 1}, 3.9),
        ({"comp_fit": None}, 4.0),  # unknown comp rescales, does not move the score
        ({"soft_flags": ["comp_below_floor"]}, 3.5),
        ({"soft_flags": ["comp_below_floor", "repost", "stale_posting"]}, 2.5),
        ({"hard_dq": "visa_not_offered"}, 2.5),
        ({"archetype_fit": 1, "comp_fit": 1, "location_fit": 1, "cv_match": 1, "soft_flags": ["repost"] * 6}, 0.0),
        ({"archetype_fit": None, "comp_fit": None, "location_fit": None, "cv_match": None}, 0.0),
    ],
)
def test_triage_formula(kw, expected):
    assert compute_triage_5(triage(**kw)) == expected


def test_hard_dq_never_raises_a_low_score():
    assert compute_triage_5(triage(archetype_fit=1, comp_fit=1, location_fit=1, cv_match=1, hard_dq="visa_not_offered")) == 1.0


@pytest.mark.parametrize(("score", "verdict"), [(5.0, "PASS"), (3.5, "PASS"), (3.4, "MARGINAL"), (3.0, "MARGINAL"), (2.9, "FAIL"), (None, "FAIL")])
def test_triage_verdict_edges(score, verdict):
    assert triage_verdict(score) == verdict


def test_fit_properties_over_random_scores():
    import random

    from jhp.scoring.weights import DIMENSIONS
    rng = random.Random(7)
    for _ in range(300):
        scores = {d: (rng.randint(0, 100), rng.choice(["supported", "partial", "unknown"])) for d in DIMENSIONS}
        drop = frozenset(rng.sample(list(DIMENSIONS)[:4], rng.randint(0, 3)))
        flags = rng.randint(0, 6)
        result = compute_fit(scores, DEFAULT_WEIGHTS, drop=drop, soft_flags=flags)
        assert 0 <= result.fit_100 <= 100 and 0 <= result.penalties <= 30
        assert sum(result.weights_used.values()) == pytest.approx(100)
        assert band_for_fit(result.fit_100) in {"strong_apply", "apply", "consider", "skip"}
        better = {d: (min(100, s + 5), lvl) for d, (s, lvl) in scores.items()}
        assert compute_fit(better, DEFAULT_WEIGHTS, drop=drop, soft_flags=flags).fit_100 >= result.fit_100


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_profile_weights_raise_score_input_error(bad):
    with pytest.raises(ScoreInputError):
        resolve_weights({"skills_match": bad})
