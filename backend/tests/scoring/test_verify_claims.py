"""The model's claims about the candidate count only when a confirmed fact is cited for them."""
import json

import pytest
from contracts.models import Evaluation
from jhp.scoring.evaluate import EvalContext, score_evaluation, verified_evaluation

from tests.scoring.conftest import POSTING_TEXT, SHEET


def requirement(match, ids, importance="critical", quote="Python, PyTorch, SQL", tier="stated", text="Python"):
    return {"requirement": text, "jd_quote": quote, "importance": importance, "evidence_tier": tier, "match": match, "fact_ids": ids}


def run(make_eval, make_profile, sheet=SHEET, text=POSTING_TEXT, **changes):
    data = {**make_eval().model_dump(mode="json"), **changes}
    evaluation = Evaluation.model_validate(data)
    result = score_evaluation(evaluation, EvalContext(posting_text=text, profile=make_profile(), profile_brief=sheet.text, sheet=sheet))
    return result, verified_evaluation(evaluation, result)


@pytest.mark.parametrize(("match", "ids", "stored", "kept"), [
    ("yes", [3], "yes", [3]), ("partial", [3], "partial", [3]), ("yes", [], "unknown", []), ("partial", [], "unknown", []),
    ("yes", [99], "unknown", []), ("yes", [3, 99], "yes", [3]), ("no", [], "no", []), ("unknown", [3], "unknown", [3]),
])
def test_a_match_needs_an_existing_confirmed_fact(make_eval, make_profile, match, ids, stored, kept):
    result, shown = run(make_eval, make_profile, requirements=[requirement(match, ids)])
    assert (shown.requirements[0].match, shown.requirements[0].fact_ids) == (stored, kept)
    noted = [n.code for n in shown.verification.notes]
    assert ("unsupported_match" in noted) is (stored != match)
    assert result.requirements == tuple(shown.requirements)


def test_a_strength_without_a_confirmed_fact_is_removed_everywhere(make_eval, make_profile):
    result, shown = run(make_eval, make_profile, strengths=[
        {"text": "Extensive leadership experience", "kind": "supported_by_resume", "skill_tag": None, "fact_ids": []},
        {"text": "Invented", "kind": "existing", "skill_tag": None, "fact_ids": [99]},
        {"text": "Ships PyTorch models", "kind": "supported_by_resume", "skill_tag": None, "fact_ids": [3, 99]}])
    assert [(s.text, s.fact_ids) for s in shown.strengths] == [("Ships PyTorch models", [3])]
    assert result.fit_summary == "Ships PyTorch models"
    assert [n.code for n in shown.verification.notes] == ["unsupported_strength"] * 2


def test_all_strengths_can_go(make_eval, make_profile):
    result, shown = run(make_eval, make_profile, strengths=[{"text": "Great leader", "kind": "existing", "skill_tag": None, "fact_ids": []}])
    assert shown.strengths == [] and result.fit_summary == ""


@pytest.mark.parametrize("dimension", ["skills_match", "experience_level"])
def test_the_posting_is_no_evidence_about_the_candidate(make_eval, make_profile, dimension):
    """The reported case: experience 90 'supported' by a quote of what the posting asks for."""
    data = make_eval().model_dump(mode="json")
    for dim in data["dimensions"]:
        if dim["id"] == dimension:
            dim.update(score_0_100=95, evidence_level="supported", evidence=[{"quote": "3+ years of experience", "source": "jd"}])
    honest, _ = run(make_eval, make_profile)
    result, shown = run(make_eval, make_profile, dimensions=data["dimensions"])
    assert honest.dimensions[dimension][1] != "unknown"
    assert result.dimensions[dimension] == (95, "unknown")  # capped at 60 by weights.effective_score
    assert result.record.fit_100 < honest.record.fit_100
    assert next(d for d in shown.dimensions if d.id == dimension).evidence_level == "unknown"


def test_a_quote_of_the_users_targets_is_no_evidence_of_a_skill(make_eval, make_profile):
    data = make_eval().model_dump(mode="json")
    data["dimensions"][0]["evidence"] = [{"quote": "Target titles: Principal Engineer", "source": "profile"}]
    evaluation = Evaluation.model_validate(data)
    context = EvalContext(posting_text=POSTING_TEXT, profile=make_profile(), sheet=SHEET,
                          profile_brief="Target titles: Principal Engineer\n\n" + SHEET.text)
    assert score_evaluation(evaluation, context).dimensions["skills_match"][1] == "unknown"


def test_the_computed_values_are_stored_for_the_job_page(make_eval, make_profile):
    _, shown = run(make_eval, make_profile)
    v = shown.verification
    assert (v.total_months, v.professional_months, v.internship_months, v.highest_degree) == (48, 48, 0, "bachelor")


@pytest.mark.anyio
async def test_an_unconfirmed_fact_cannot_be_cited_end_to_end(scorer, router, ingest_job, engine):
    from contracts import tables
    from sqlalchemy import select, update
    with engine.begin() as conn:
        conn.execute(update(tables.fact_base).where(tables.fact_base.c.id == 3).values(status="unverified"))
    await scorer.evaluate(ingest_job())
    with engine.connect() as conn:
        stored = json.loads(conn.execute(select(tables.job_scores.c.evaluation)).scalar())
    assert stored["requirements"][0]["match"] == "unknown" and stored["strengths"] == []
