"""The hard checks decide two gates of their own, through the existing gate and verdict rules."""
import json

import pytest
from contracts.models import Evaluation
from jhp.scoring.evaluate import EvalContext, score_evaluation, verified_evaluation
from jhp.scoring.factsheet import FactSheet

from tests.scoring.conftest import FACT_QUOTES, QUOTE, SHEET
from tests.scoring.test_verify_claims import requirement

LEAD = ("Build and ship ranking models. Python, PyTorch, SQL.\nQualifications:\nPh.D. or M.Sc. in Computer Science or an AI-related discipline.\n"
        "Minimum 10\u201312 years of experience in AI research and product development, with at least 3 years leading R&D teams.")
JUNIOR = FactSheet(SHEET.text, SHEET.ids, 6, 9, 15, "bachelor", (), 0)


def lying(make_eval, score=95, requirements=None):
    """What the model answered in the reported run: everything matches, nothing is missing."""
    data = make_eval().model_dump(mode="json")
    for dim in data["dimensions"]:
        dim.update(score_0_100=score, evidence_level="supported")
        dim["evidence"] = [{"quote": QUOTE, "source": "jd"}] + ([{"quote": FACT_QUOTES[dim["id"]], "source": "profile"}] if dim["id"] in FACT_QUOTES else [])
    data["risk_flags"] = []
    data["gaps"] = [{"text": "No specific gaps identified", "kind": "gap", "skill_tag": None}]
    data["requirements"] = requirements if requirements is not None else [
        requirement("yes", [3], quote="Minimum 10\u201312 years of experience in AI research", text="10-12 years"),
        requirement("yes", [3], quote="Ph.D. or M.Sc. in Computer Science", text="PhD or MSc"),
        requirement("yes", [3], quote="at least 3 years leading R&D teams", text="3 years leading")]
    return Evaluation.model_validate(data)


def run(make_eval, make_profile, text=LEAD, sheet=JUNIOR, **kw):
    evaluation = lying(make_eval, **kw)
    result = score_evaluation(evaluation, EvalContext(posting_text=text, profile=make_profile(), profile_brief=sheet.text, sheet=sheet))
    return result, verified_evaluation(evaluation, result)


def test_the_reported_job_is_skipped_with_the_quotes_whatever_the_model_says(make_eval, make_profile):
    result, shown = run(make_eval, make_profile)
    assert result.record.verdict == "Skip (gate)" and set(result.gates.failed) == {"experience", "education"}
    assert "10\u201312 years" in shown.gates.experience.quote and "M.Sc." in shown.gates.education.quote
    assert [r.match for r in shown.requirements] == ["no", "no", "no"]
    assert result.gaps.startswith("the posting asks for 10+ years") and "master's degree" in result.gaps


def test_the_same_posting_suits_a_senior_candidate(make_eval, make_profile):
    senior = FactSheet(SHEET.text, SHEET.ids, 150, 0, 150, "phd", (2,), 60)
    result, shown = run(make_eval, make_profile, sheet=senior)
    assert result.record.verdict == "Strong apply" and [r.match for r in shown.requirements] == ["yes"] * 3
    assert shown.gates.experience.verdict == shown.gates.education.verdict == "PASS"


def test_a_failed_check_needs_no_help_from_the_model(make_eval, make_profile):
    result, _ = run(make_eval, make_profile, requirements=[])
    assert result.record.verdict == "Skip (gate)"


def test_a_flag_is_shown_and_does_not_hold_the_job_back(make_eval, make_profile):
    text = "Build and ship ranking models. Python, PyTorch, SQL. Minimum 3 years of experience."
    result, shown = run(make_eval, make_profile, text=text, requirements=[requirement("yes", [3], quote="Minimum 3 years of experience")])
    assert shown.gates.experience.verdict == "FLAG" and not result.review_required
    assert result.record.verdict in ("Apply", "Strong apply") and shown.requirements[0].match == "partial"


def test_a_silent_posting_passes_both_gates(make_eval, make_profile):
    _, shown = run(make_eval, make_profile, text="Build and ship ranking models. Python, PyTorch, SQL.", requirements=[])
    assert [(g.verdict, g.note, g.quote) for g in (shown.gates.experience, shown.gates.education)] == [("PASS", "not stated", None)] * 2


@pytest.mark.anyio
async def test_end_to_end_the_job_is_not_queued_and_the_gates_are_stored(scorer, router, ingest_job, engine, make_eval):
    from contracts import tables
    from sqlalchemy import select
    router.answers["contracts.models.Evaluation"] = lying(make_eval).model_dump(mode="json")
    job = ingest_job(description_text=LEAD)  # the candidate of the fixtures has 4 years and a bachelor's degree
    record = await scorer.evaluate(job)
    with engine.connect() as conn:
        status = conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job)).scalar()
        gates = json.loads(conn.execute(select(tables.job_scores.c.gates)).scalar())
    assert record.verdict == "Skip (gate)" and status == "Below threshold" and scorer.select_top(5) == []
    assert gates["experience"]["verdict"] == gates["education"]["verdict"] == "FAIL" and gates["experience"]["source"] == "code"
