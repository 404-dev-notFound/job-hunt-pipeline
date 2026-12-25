import json

import pytest
from contracts import tables
from contracts.ports import LLMError
from jhp.scoring.bands import min_fit_for
from jhp.scoring.service import ScoringError, profile_brief
from sqlalchemy import select

pytestmark = pytest.mark.anyio


def score_rows(engine, job_id=None):
    stmt = select(tables.job_scores).order_by(tables.job_scores.c.id)
    if job_id:
        stmt = stmt.where(tables.job_scores.c.job_id == job_id)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(stmt).mappings()]


def job_status(engine, job_id):
    with engine.connect() as conn:
        return conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job_id)).scalar_one()


async def test_triage_pass_records_a_row_and_queues_the_job(scorer, engine, ingest_job, router):
    job = ingest_job()
    record = await scorer.triage(job)
    assert record.verdict == "Triage PASS" and record.score_5 == 4.6
    [row] = score_rows(engine, job)
    assert row["scorer"] == "triage" and row["triage_5"] == record.score_5 and row["model"] == "fake-model"
    assert job_status(engine, job) == "Queued"  # PASS goes on to evaluate
    assert router.requests[0].tier == "triage" and router.requests[0].prompt_name == "triage"


async def test_triage_fail_moves_to_below_threshold(scorer, engine, ingest_job, router, repo):
    router.answers["contracts.models.TriageOutput"] = {
        "archetype_fit": 1, "comp_fit": 1, "location_fit": 1, "cv_match": 1, "soft_flags": [], "hard_dq": None, "reason": "no",
    }
    job = ingest_job()
    record = await scorer.triage(job)
    assert record.verdict == "Triage FAIL"
    assert job_status(engine, job) == "Below threshold" and repo.scores[job][0] == 1.0


async def test_pass_zero_filters_spend_no_tokens(scorer, engine, ingest_job, router, make_posting, profile):
    # a job whose posting carries a recorded filter failure is skipped without a model call
    job = ingest_job()
    with engine.begin() as conn:
        conn.execute(tables.postings.update().values(guard_report=json.dumps({"filters": ["skipped_visa"], "severity": "none"})))
    record = await scorer.triage(job)
    assert router.requests == [] and record.verdict == "Skip (filter)"
    assert score_rows(engine, job)[0]["scorer"] == "rules" and json.loads(score_rows(engine, job)[0]["filter_fail"]) == ["skipped_visa"]
    assert job_status(engine, job) == "Below threshold"


async def test_evaluate_computes_the_number_in_code_and_queues(scorer, engine, ingest_job, router, profile):
    answers = router.answers["contracts.models.Evaluation"]
    answers = json.loads(json.dumps(answers))
    for dim in answers["dimensions"]:
        dim["score_0_100"] = 92
    answers["risk_flags"] = []
    router.answers["contracts.models.Evaluation"] = answers
    job = ingest_job()
    record = await scorer.evaluate(job)
    assert record.fit_100 >= 80 and record.band in {"apply", "strong_apply"}
    row = score_rows(engine, job)[0]
    assert row["scorer"] == "evaluate" and row["rubric_version"] == "rubric_v2" and row["prompt_version"] == "evaluate@1"
    assert row["input_hash"] and json.loads(row["gates"])["location"]["verdict"] == "PASS"
    assert job_status(engine, job) == "Queued"


async def test_below_threshold_evaluation_is_parked(scorer, engine, ingest_job, router):
    uniform_eval(router, 78)
    job = ingest_job()
    record = await scorer.evaluate(job)
    assert record.fit_100 == 78 and job_status(engine, job) == "Below threshold"


@pytest.mark.parametrize("method", ["triage", "evaluate"])
async def test_user_owned_jobs_are_not_scored_at_all(scorer, engine, ingest_job, set_status_job, router, repo, method):
    job = ingest_job()
    set_status_job(job, "Applied")
    with pytest.raises(ScoringError, match="user-owned"):
        await getattr(scorer, method)(job)
    assert router.requests == [] and score_rows(engine, job) == [] and job not in repo.scores
    assert job_status(engine, job) == "Applied"


async def test_gate_fail_skip_number_unchanged_end_to_end(scorer, engine, ingest_job, router):
    answers = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    answers["gates"]["language"] = {"verdict": "PASS", "note": "x", "quote": None, "required": ["pl"]}
    router.answers["contracts.models.Evaluation"] = answers
    job = ingest_job(description_text="Python, PyTorch, SQL. Dubai office. Fluent Polish is required for the Warsaw team.")
    record = await scorer.evaluate(job)
    assert record.verdict == "Skip (gate)" and record.fit_100 == 79
    assert job_status(engine, job) == "Below threshold"


async def test_bad_model_output_is_a_bad_output_error(scorer, router, ingest_job):
    router.answers["contracts.models.Evaluation"] = {"fit_100": 100}
    with pytest.raises(LLMError) as err:
        await scorer.evaluate(ingest_job())
    assert err.value.code == "bad_output"


async def test_model_cannot_inject_a_total(scorer, router, ingest_job):
    answers = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    answers["fit_100"] = 100
    answers["score_5"] = 5
    router.answers["contracts.models.Evaluation"] = answers
    with pytest.raises(LLMError):
        await scorer.evaluate(ingest_job())


async def test_router_errors_propagate_unchanged(scorer, router, ingest_job):
    router.error = LLMError("budget_stopped")
    with pytest.raises(LLMError) as err:
        await scorer.triage(ingest_job())
    assert err.value.code == "budget_stopped"


async def test_unknown_job_and_posting_less_job(scorer, engine):
    with pytest.raises(ScoringError):
        await scorer.triage("J-9999")
    with engine.begin() as conn:
        conn.execute(tables.jobs.insert().values(job_id="J-0777", status="Needs scoring", created_at="2026-12-10T00:00:00+00:00"))
    with pytest.raises(ScoringError):
        await scorer.evaluate("J-0777")


async def test_select_top_orders_by_score_and_excludes_review_and_gate_fails(scorer, engine, ingest_job, router):
    def evaluation(score, **patch):
        data = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
        for dim in data["dimensions"]:
            dim["score_0_100"] = score
        data["risk_flags"] = []
        data["gates"].update(patch)
        return data

    jobs = {}
    for name, score, patch in [("high", 95, {}), ("mid", 85, {}), ("low", 70, {}),
                               ("gate", 99, {"language": {"verdict": "FAIL", "note": "x", "quote": None, "required": []}}),
                               ("review", 97, {"location": {"verdict": "FLAG", "note": "x", "quote": None}})]:
        router.answers["contracts.models.Evaluation"] = evaluation(score, **patch)
        jobs[name] = ingest_job()
        await scorer.evaluate(jobs[name])
    # "gate" FAIL without a verifying quote is only FLAG (language): it is held for review too, so neither is selected
    assert scorer.select_top(10) == [jobs["high"], jobs["mid"]]
    assert scorer.select_top(1) == [jobs["high"]]
    assert scorer.select_top(0) == []


def test_profile_brief_holds_only_profile_text(profile):
    brief = profile_brief(profile)
    assert "ML engineer" in brief and "Dubai" in brief and len(brief) <= 6000


async def test_duplicate_dimensions_from_the_model_are_a_bad_output(scorer, router, ingest_job):
    data = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    data["dimensions"] = [dict(data["dimensions"][0], score_0_100=0), dict(data["dimensions"][0], score_0_100=100)]
    router.answers["contracts.models.Evaluation"] = data
    with pytest.raises(LLMError) as err:
        await scorer.evaluate(ingest_job())
    assert err.value.code == "bad_output"


# ---- one rule: the displayed score against the user's threshold --------------------------------------------------------

def uniform_eval(router, score):
    data = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    for dim in data["dimensions"]:
        dim["score_0_100"] = score
    data["risk_flags"] = []
    router.answers["contracts.models.Evaluation"] = data


@pytest.mark.parametrize(("fit", "shown", "queued"), [(78, 3.9, False), (79, 4.0, True), (80, 4.0, True), (89, 4.5, True), (60, 3.0, False)])
async def test_a_job_qualifies_when_the_score_it_shows_reaches_the_threshold(scorer, engine, ingest_job, router, fit, shown, queued):
    uniform_eval(router, fit)
    job = ingest_job()
    record = await scorer.evaluate(job)
    assert (record.fit_100, record.score_5) == (fit, shown)
    assert (job_status(engine, job) == "Queued") is queued
    assert (job in scorer.select_top(5)) is queued


async def test_select_top_ignores_a_row_below_the_threshold_even_when_queued(scorer, engine, ingest_job, router, set_status_job):
    uniform_eval(router, 78)
    job = ingest_job()
    await scorer.evaluate(job)
    set_status_job(job, "Queued")  # e.g. moved by hand
    assert scorer.select_top(5) == []


@pytest.mark.parametrize(("min_score", "fit", "queued"), [(3.5, 70, True), (3.5, 69, True), (3.5, 68, False), (4.5, 88, False), (4.5, 89, True), (1.0, 58, False)])
async def test_the_users_own_threshold_decides(scorer, engine, ingest_job, router, profile, min_score, fit, queued):
    """1.0 with 58: shown as 2.9, in the skip band; the page says Skip, so nothing is prepared."""
    scorer._profile = lambda: profile.model_copy(update={"min_score": min_score})
    uniform_eval(router, fit)
    job = ingest_job()
    await scorer.evaluate(job)
    assert (job_status(engine, job) == "Queued") is queued and (job in scorer.select_top(5)) is queued


@pytest.mark.parametrize(("min_score", "min_fit"), [(4.0, 79), (4.025, 81), (4.1, 81), (3.9, 77), (4.975, 99), (5.0, 99), (0.0, 0)])
def test_the_threshold_as_a_fit(min_score, min_fit):
    assert min_fit_for(min_score) == min_fit
