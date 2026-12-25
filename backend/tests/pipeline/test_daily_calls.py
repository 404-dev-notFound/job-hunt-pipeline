"""A run plans only as much AI work as the provider's daily request limit still allows, and says so."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.llm.errors import ProviderError
from tests.pipeline.harness import make_harness


@pytest.fixture
def h(engine, clock, tmp_path):
    return make_harness(engine, clock, tmp_path)


class Left:
    def __init__(self, left):
        self.left = left

    def remaining(self):
        return self.left


def add_jobs(h, engine, n, status="Needs scoring", scores=()):
    for i in range(1, n + 1):
        h.jobs.add_job(f"J-{i:04d}", status=status)
    with engine.begin() as conn:
        for i, score in enumerate(scores, start=1):
            conn.execute(insert(tables.job_scores).values(job_id=f"J-{i:04d}", scorer="triage", triage_5=score, created_at="2026-12-09T06:00:00Z"))


def test_ten_postings_are_all_scored_when_the_day_has_room(h, engine):
    add_jobs(h, engine, 10)
    h.svc.daily_calls = Left(450)
    run = h.new_run()
    h.execute(run)
    assert len(h.scorer.triaged) == len(h.scorer.evaluated) == 10
    assert "requests are left today" not in (h.store.get_run(run.id).notes or "")


@pytest.mark.parametrize(("left", "triaged"), [(8, 4), (1, 0), (0, 0)])
def test_fewer_postings_are_screened_when_little_is_left(h, engine, left, triaged):
    add_jobs(h, engine, 10)
    h.svc.daily_calls = Left(left)
    run = h.new_run()
    h.execute(run)
    assert len(h.scorer.triaged) == triaged
    assert f"triage: at most {left // 2} jobs, because {left} AI requests are left today" in h.store.get_run(run.id).notes


def test_the_most_promising_jobs_are_evaluated_first_when_not_all_can_be(h, engine):
    add_jobs(h, engine, 4, status="Queued", scores=(2.6, 4.9, 3.0, 4.2))
    h.svc.daily_calls = Left(2)
    h.execute(h.new_run())
    assert sorted(h.scorer.evaluated) == ["J-0002", "J-0004"]


def test_a_used_up_day_ends_the_ai_work_of_the_run_without_counting_against_jobs(h, engine):
    from sqlalchemy import select

    from jhp.llm.governor import quota_exhausted

    add_jobs(h, engine, 5)
    h.scorer.llm_error = quota_exhausted(datetime(2026, 12, 26, 8, tzinfo=timezone.utc))
    run = h.new_run()
    assert h.execute(run) == "partial"
    s = tables.run_steps
    with engine.connect() as conn:
        rows = conn.execute(select(s.c.status, s.c.error_code).where(s.c.run_id == run.id, s.c.name == "triage")).all()
    assert [r.status for r in rows].count("failed") == 1 and {r.error_code for r in rows} == {"quota_exhausted"}
    assert "resets at midnight Pacific time (08:00 UTC)" in h.store.get_run(run.id).notes
    assert isinstance(h.scorer.llm_error, ProviderError)


def test_a_job_that_has_its_evaluation_is_not_paid_for_again(h, engine):
    add_jobs(h, engine, 2)
    h.execute(h.new_run())
    h.execute(h.new_run())
    assert len(h.scorer.triaged) == len(h.scorer.evaluated) == 2
