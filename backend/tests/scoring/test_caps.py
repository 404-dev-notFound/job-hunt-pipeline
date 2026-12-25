"""Score caps: requirements that are unmet or unproven limit the number, whatever the dimension scores say."""
import pytest
from contracts.models import Requirement
from jhp.scoring.caps import CRITICAL_UNKNOWN_CAP, CRITICAL_UNMET_CAP, IMPORTANT_UNMET_CAP, score_cap

from tests.scoring.conftest import SHEET
from tests.scoring.test_hard_gates import run
from tests.scoring.test_verify_claims import requirement

TEXT = "Build and ship ranking models. Python, PyTorch, SQL. Kubernetes in production. Azure ML Studio daily."
K8S, AZURE = "Kubernetes in production", "Azure ML Studio daily"


def reqs(*items):
    return [Requirement.model_validate(requirement(match, [3] if match in ("yes", "partial") else [], importance, quote))
            for match, importance, quote in items]


@pytest.mark.parametrize(("items", "cap"), [
    ([], None), ([("yes", "critical", K8S)], None), ([("partial", "critical", K8S)], None),
    ([("no", "critical", K8S)], CRITICAL_UNMET_CAP), ([("unknown", "critical", K8S)], CRITICAL_UNKNOWN_CAP),
    ([("no", "high", K8S)], None), ([("no", "high", K8S), ("no", "high", AZURE)], IMPORTANT_UNMET_CAP),
    ([("unknown", "high", K8S), ("unknown", "high", AZURE)], None), ([("no", "preferred", K8S), ("no", "meaningful", AZURE)], None),
    ([("no", "critical", K8S), ("unknown", "critical", AZURE)], CRITICAL_UNMET_CAP),
    ([("no", "high", K8S), ("no", "high", AZURE), ("unknown", "critical", K8S)], IMPORTANT_UNMET_CAP),
    ([("no", "critical", "never written in the posting")], None),  # an invented requirement costs nothing
])
def test_the_cap_of_each_combination(items, cap):
    assert score_cap(reqs(*items), TEXT, hard_failed=False) == cap


def test_a_failed_hard_check_caps_like_an_unmet_critical_requirement():
    assert score_cap([], TEXT, hard_failed=True) == CRITICAL_UNMET_CAP


def test_the_values_are_pinned():
    assert (CRITICAL_UNMET_CAP, IMPORTANT_UNMET_CAP, CRITICAL_UNKNOWN_CAP) == (49, 64, 78)


@pytest.mark.parametrize(("match", "fit", "band"), [("no", 49, "skip"), ("unknown", 78, "consider"), ("yes", 95, "strong_apply")])
def test_the_number_the_band_and_the_confidence(make_eval, make_profile, match, fit, band):
    result, shown = run(make_eval, make_profile, text=TEXT, sheet=SHEET, requirements=[requirement(match, [3] if match == "yes" else [], quote=K8S)])
    assert (result.record.fit_100, result.record.band) == (fit, band)
    assert result.record.confidence == ("medium" if match == "unknown" else "high")
    assert shown.verification.score_cap == (None if match == "yes" else fit)


@pytest.mark.parametrize("score", [79, 80, 90, 100])
def test_an_unproven_critical_requirement_never_qualifies_at_4_0(make_eval, make_profile, score):
    from jhp.scoring.service import clears_threshold
    result, _ = run(make_eval, make_profile, text=TEXT, sheet=SHEET, score=score, requirements=[requirement("unknown", [], quote=K8S)])
    assert result.record.score_5 == 3.9
    assert not clears_threshold(result.record.fit_100, result.record.band, make_profile(min_score=4.0))


def test_a_cap_never_raises_a_score(make_eval, make_profile):
    result, _ = run(make_eval, make_profile, text=TEXT, sheet=SHEET, score=30, requirements=[requirement("no", [], quote=K8S)])
    assert result.record.fit_100 == 30
