"""Re-review S-c: what honest and sloppy evaluations score. The verified-quote rule needs the evaluate prompt (WP4) to ask
for VERBATIM quotes for every dimension; these tests document the resulting score distribution."""
import pytest
from contracts.models import Evaluation
from jhp.scoring.evaluate import EvalContext, score_evaluation
from jhp.scoring.schema import fold_for_match, quote_in

from tests.scoring.conftest import FACT_QUOTES, SHEET

POSTING = ("Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. The team's culture is open - and "
           "blunt. Office in Dubai, hybrid. Salary AED 25,000 - 32,000 per month.")
ARABIC = "\u0646\u0628\u0646\u064a \u0646\u0645\u0627\u0630\u062c \u062a\u0631\u062a\u064a\u0628. \u0628\u0627\u064a\u062b\u0648\u0646 \u0648 SQL. \u0627\u0644\u0645\u0643\u062a\u0628 \u0641\u064a \u062f\u0628\u064a."
BRIEF = "Machine learning engineer who ships ranking models in production. Based in Dubai."
SCORES = {"skills_match": 90, "experience_level": 85, "culture_behavioral": 80, "career_direction": 90, "compensation": 85}


def evaluation(make_eval, quotes, source="jd", facts=True):
    base = make_eval(bare=True).model_dump(mode="json")
    base["risk_flags"] = []
    base["dimensions"] = [
        {"id": d, "score_0_100": SCORES[d], "evidence_level": "supported", "rationale": "x",
         "evidence": [{"quote": quotes[d], "source": source},
                      *([{"quote": FACT_QUOTES[d], "source": "profile"}] if facts and d in FACT_QUOTES else [])] if quotes.get(d) else []}
        for d in SCORES]
    return Evaluation.model_validate(base)


def score(make_eval, make_profile, quotes, text=POSTING, source="jd", facts=True):
    ctx = EvalContext(posting_text=text, profile=make_profile(), profile_brief=BRIEF + "\n\n" + SHEET.text, sheet=SHEET)
    return score_evaluation(evaluation(make_eval, quotes, source, facts), ctx).record


VERBATIM = {"skills_match": "Python, PyTorch, SQL", "experience_level": "3+ years of experience", "culture_behavioral": "open - and blunt",
            "career_direction": "Build and ship ranking models", "compensation": "AED 25,000 - 32,000 per month"}


def test_verbatim_quotes_score_in_the_apply_band(make_eval, make_profile):
    record = score(make_eval, make_profile, VERBATIM)
    assert (record.fit_100, record.band, record.verdict) == (87, "apply", "Apply") and record.confidence == "high"


def test_arabic_postings_score_like_english_ones(make_eval, make_profile):
    quotes = {d: ARABIC.split(".")[i % 3].strip() for i, d in enumerate(SCORES)}
    record = score(make_eval, make_profile, quotes, text=ARABIC)
    assert record.fit_100 >= 80 and record.band in {"apply", "strong_apply"}


def test_profile_sourced_quotes_verify_against_the_profile_brief(make_eval, make_profile):
    quotes = {d: "ships ranking models in production" for d in SCORES}
    record = score(make_eval, make_profile, quotes, source="profile")
    assert record.fit_100 >= 80


def test_smart_punctuation_scores_like_verbatim(make_eval, make_profile):
    pretty = dict(VERBATIM, culture_behavioral="open \u2013 and blunt", compensation="AED 25,000 \u2013 32,000\u00a0per month",
                  career_direction="The team\u2019s culture is open")
    assert score(make_eval, make_profile, pretty).fit_100 == score(make_eval, make_profile, VERBATIM).fit_100


def test_ellipsis_quotes_verify_when_each_fragment_does(make_eval, make_profile):
    quotes = dict(VERBATIM, skills_match="Python, PyTorch ... 3+ years of experience", experience_level="Build and ship\u2026Office in Dubai")
    assert score(make_eval, make_profile, quotes).fit_100 == score(make_eval, make_profile, VERBATIM).fit_100


def test_paraphrased_quotes_are_capped_and_flagged_as_low_confidence(make_eval, make_profile):
    paraphrase = {d: "strong experience with python and deep learning" for d in SCORES}
    record = score(make_eval, make_profile, paraphrase, facts=False)
    assert record.fit_100 < 70 and record.band in {"consider", "skip"} and record.confidence == "low"


def test_no_quotes_at_all_is_never_better_than_a_paraphrase(make_eval, make_profile):
    assert score(make_eval, make_profile, {}).fit_100 <= score(make_eval, make_profile, VERBATIM).fit_100 - 20


@pytest.mark.parametrize(("quote", "text", "ok"), [
    ("it\u2019s a team", "it's a team of 5", True), ("Python \u2014 PyTorch", "Python - PyTorch stack", True),
    ("Python... SQL stack", "Python, PyTorch and SQL stack", False),  # first fragment 'Python' is shorter than 8
    ("Build and ship ... Office in Dubai", "Build and ship models. Office in Dubai", True),
    ("Office in Dubai ... Build and ship", "Build and ship models. Office in Dubai", False),  # out of order
    ("soft\u00adhyphen text", "softhyphen text here", True), ("", "x", False), ("short", "short text", False),
])
def test_quote_matching_rules(quote, text, ok):
    assert quote_in(quote, text) is ok


def test_fold_for_match_is_idempotent():
    for text in ("It\u2019s \u201cquoted\u201d \u2013 ok\u2026", "A\u00a0B"):
        assert fold_for_match(fold_for_match(text)) == fold_for_match(text)
