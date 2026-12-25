"""Triage failures are bounded like evaluate failures: ten poison postings cannot starve scoring (reviewer B2)."""
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from contracts import tables
from contracts.models import NormalizedPosting, Profile
from contracts.ports import LLMError
from jhp.domain.ingest import SqlIngestService
from jhp.llm.prompts import PromptLibrary
from jhp.scoring.service import SqlScorer
from jhp.wiring import LibraryPrompts
from tests.description_texts import long_enough
from tests.domain.fakes import FakeJobsRepo
from tests.pipeline.harness import make_harness
from tests.scoring.conftest import FakeRouter

BASE = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "normalized_posting.json").read_text("utf-8"))
TRIAGE = "contracts.models.TriageOutput"
POISON = "POISONOUS-POSTING"


@pytest.fixture
def board(engine, clock, tmp_path):
    profile = Profile(target_titles=["machine learning engineer"], target_locations=["Dubai"], languages=["English (C1)"])
    router, repo = FakeRouter(), FakeJobsRepo(engine)
    good = router.answers[TRIAGE]

    def triage(req):
        if POISON in req.untrusted_text:
            raise LLMError("bad_output", "refused")
        return good

    router.answers[TRIAGE] = triage
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    h.svc.scorer = SqlScorer(engine, router, repo, lambda: profile, clock, prompts=LibraryPrompts(PromptLibrary()))
    h.svc.ingest = SqlIngestService(engine, repo, lambda: profile, clock)

    def post(n, text):
        h.inbox.add(NormalizedPosting.model_validate({**BASE, "company": f"Example{n} Corp", "url": f"https://jobs{n}.example.com/p/{n}",
                                                     "apply_url": None, "listing_identity": None, "requisition_id": None,
                                                     "description_text": long_enough(text)}))

    return h, router, post


def statuses(engine):
    with engine.connect() as conn:
        return {r.company: r.status for r in conn.execute(select(tables.jobs.c.company, tables.jobs.c.status))}


def run(h, clock, hours):
    clock.advance(hours=hours)
    h.execute(h.new_run())


def poison_calls(router):
    return len([r for r in router.requests if r.output_model == TRIAGE and POISON in r.untrusted_text])


def test_ten_poison_postings_do_not_starve_a_good_newer_one(board, engine, clock):
    h, router, post = board
    for n in range(10):
        post(n, f"{POISON} Build things in Python, PyTorch and SQL. Hybrid in Dubai. {n}")
    post(99, "Build and ship ranking models. Python, PyTorch, SQL. 3+ years of experience. Hybrid in Dubai.")
    run(h, clock, 1)  # the window of ten is the oldest ten: all poison
    assert statuses(engine)["Example99 Corp"] == "Needs scoring" and poison_calls(router) == 10
    run(h, clock, 2)  # jobs with fewer failed attempts go first: the good job is scored in the second run
    assert statuses(engine)["Example99 Corp"] != "Needs scoring"
    for _ in range(8):
        run(h, clock, 30)
    assert poison_calls(router) == 30  # three attempts each, then never again
    final = statuses(engine)
    assert all(final[f"Example{n} Corp"] == "Below threshold" for n in range(10))  # visibly parked, not silently stuck
    with engine.connect() as conn:
        notes = {r.note for r in conn.execute(select(tables.status_events.c.note).where(tables.status_events.c.to_status == "Below threshold"))}
    assert any("triage failed repeatedly" in (n or "") for n in notes)


def test_a_timeout_in_triage_is_bounded_too(board, engine, clock):
    h, router, post = board

    def slow(_req):
        raise LLMError("timeout", "slow")

    router.answers[TRIAGE] = slow
    post(1, "Build and ship ranking models. Python, PyTorch, SQL. Hybrid in Dubai.")
    for _ in range(12):
        run(h, clock, 50)
    assert len([r for r in router.requests if r.output_model == TRIAGE]) == 6
    assert statuses(engine)["Example1 Corp"] == "Below threshold"


def test_rate_limits_never_exhaust_a_triage(board, engine, clock):
    h, router, post = board

    def limited(_req):
        raise LLMError("rate_limited", "429")

    router.answers[TRIAGE] = limited
    post(1, "Build and ship ranking models. Python, PyTorch, SQL. Hybrid in Dubai.")
    for n in range(1, 8):
        run(h, clock, 0)
        assert len([r for r in router.requests if r.output_model == TRIAGE]) == n
    assert statuses(engine)["Example1 Corp"] == "Needs scoring"


def test_exhausted_jobs_are_filtered_in_sql_so_they_never_fill_the_window(engine, clock):
    from sqlalchemy import insert

    from jhp.pipeline.reads import SqlPipelineReads

    reads = SqlPipelineReads(engine)
    with engine.begin() as conn:
        for run_id in (1, 2, 3):
            conn.execute(insert(tables.runs).values(id=run_id, trigger="manual", status="succeeded", started_at="2026-12-20T06:00:00Z"))
        for n in range(1, 27):
            job = f"J-{n:04d}"
            conn.execute(insert(tables.jobs).values(job_id=job, status="Needs scoring", created_at=f"2026-12-01T06:00:{n:02d}Z"))
            for run_id in (1, 2, 3):
                conn.execute(insert(tables.run_steps).values(run_id=run_id, name="triage", job_id=job, status="failed", kind="job",
                                                            error_code="bad_output", finished_at="2026-12-20T06:00:00Z"))
        conn.execute(insert(tables.jobs).values(job_id="J-9999", status="Needs scoring", created_at="2026-12-23T06:00:00Z"))
    assert reads.jobs_needing_scoring(5, clock.now()) == ["J-9999"]
    assert reads.jobs_needing_scoring(5) == ["J-9999"]  # also without the backoff clock
    assert len(reads.jobs_triage_exhausted(100)) == 26
