"""Review R2: triage hands PASS/MARGINAL jobs to evaluate (Queued), with the REAL SqlScorer end to end,
including WP6's pipeline stages on top of it."""
import json

import pytest
from contracts import tables
from contracts.models import Profile
from contracts.tables import create_test_engine
from jhp.domain.ingest import SqlIngestService
from jhp.scoring.service import SqlScorer
from sqlalchemy import select

from tests.description_texts import long_enough
from tests.domain.fakes import FakeJobsRepo
from tests.pipeline.conftest import FakeClock
from tests.pipeline.harness import make_harness
from tests.scoring.conftest import FakeRouter, seed_facts

pytestmark = pytest.mark.anyio


def status_of(engine, job_id):
    with engine.connect() as conn:
        return conn.execute(select(tables.jobs.c.status).where(tables.jobs.c.job_id == job_id)).scalar_one()


def strong_evaluation(router, score=92):
    data = json.loads(json.dumps(router.answers["contracts.models.Evaluation"]))
    for dim in data["dimensions"]:
        dim["score_0_100"] = score
    data["risk_flags"] = []
    router.answers["contracts.models.Evaluation"] = data


@pytest.mark.parametrize(("subs", "expected"), [((5, 4, 5, 4), "Queued"), ((4, 3, 3, 3), "Queued"), ((1, 1, 1, 1), "Below threshold")])
async def test_triage_moves_pass_and_marginal_to_queued_and_fail_to_below(scorer, engine, ingest_job, router, subs, expected):
    names = ("archetype_fit", "comp_fit", "location_fit", "cv_match")
    router.answers["contracts.models.TriageOutput"] = {**dict(zip(names, subs, strict=True)), "soft_flags": [], "hard_dq": None, "reason": "r"}
    job = ingest_job()
    record = await scorer.triage(job)
    assert status_of(engine, job) == expected, record.verdict


async def test_triage_then_evaluate_then_select_top_with_the_real_scorer(scorer, engine, ingest_job, router):
    strong_evaluation(router)
    job = ingest_job()
    assert status_of(engine, job) == "Needs scoring"
    await scorer.triage(job)
    assert status_of(engine, job) == "Queued"
    assert scorer.select_top(5) == []  # not evaluated yet: never prepared on a triage score alone
    await scorer.evaluate(job)
    assert status_of(engine, job) == "Queued" and scorer.select_top(5) == [job]


async def test_a_weak_evaluation_after_a_passing_triage_ends_below_threshold(scorer, engine, ingest_job, router):
    strong_evaluation(router, 50)
    job = ingest_job()
    await scorer.triage(job)
    await scorer.evaluate(job)
    assert status_of(engine, job) == "Below threshold" and scorer.select_top(5) == []


async def test_user_owned_status_survives_a_triage_that_would_queue(scorer, engine, ingest_job, set_status_job, repo):
    job = ingest_job()
    set_status_job(job, "Skipped")
    with pytest.raises(Exception, match="user-owned"):
        await scorer.triage(job)
    assert status_of(engine, job) == "Skipped"


def test_the_pipeline_stages_run_the_real_scorer_to_ready_to_review(tmp_path, make_posting):
    engine = create_test_engine(tmp_path / "app.sqlite")
    seed_facts(engine)
    clock = FakeClock()
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=2)
    profile = Profile(target_titles=["machine learning engineer"], target_locations=["Dubai"], languages=["English (C1)"])
    router = FakeRouter()
    strong_evaluation(router)
    repo = FakeJobsRepo(engine)  # WP3's repo stand-in; WP6's harness repo does not implement create_or_merge
    h.svc.scorer = SqlScorer(engine, router, repo, lambda: profile, clock)
    h.svc.ingest = SqlIngestService(engine, repo, lambda: profile, clock)
    for n in range(3):
        h.inbox.add(make_posting(url=f"https://jobs.example.com/p/{n}", apply_url=None, listing_identity=None, company=f"Company {n}",
                                 description_text=long_enough("Python, PyTorch, SQL. Hybrid in Dubai.")))
    run = h.new_run()
    assert h.execute(run) == "succeeded"
    counts = h.store.get_run(run.id).counts
    assert counts["triaged"] == 3 and counts["evaluated"] == 3 and counts["qualified"] == 2
    with engine.connect() as conn:
        statuses = sorted(r[0] for r in conn.execute(select(tables.jobs.c.status)))
    assert statuses == ["Queued", "Ready to review", "Ready to review"]
    assert [r.tier.value for r in router.requests[:2]] in (["triage", "triage"], ["triage", "score"])
