"""A job that ran out of attempts is parked with a note, and the user can send it back: the audited user status change is
what starts the attempts again. Real jobs repository, scorer doubles."""
import pytest
from sqlalchemy import func, insert, select

from contracts import tables
from contracts.ports import LLMError
from jhp.db.jobs_repo import SqlJobsRepo
from jhp.pipeline.reads import SqlPipelineReads
from tests.pipeline.harness import make_harness


class Scorer:
    def __init__(self, inner, jobs):
        self.inner, self.jobs = inner, jobs
        self.fail = {"triage": None, "evaluate": None}
        self.calls = {"triage": 0, "evaluate": 0}

    async def triage(self, job_id):
        self.calls["triage"] += 1
        if self.fail["triage"]:
            raise LLMError(self.fail["triage"], "x")
        self.jobs.set_status(job_id, "Queued", "system", "triage PASS")

    async def evaluate(self, job_id):
        self.calls["evaluate"] += 1
        if self.fail["evaluate"]:
            raise LLMError(self.fail["evaluate"], "x")

    def select_top(self, limit):
        return []


@pytest.fixture
def h(engine, clock, tmp_path):
    harness = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    repo = SqlJobsRepo(engine, clock.now)
    harness.svc.jobs, harness.svc.reads = repo, SqlPipelineReads(engine)
    harness.svc.scorer = harness.scorer = Scorer(harness.scorer, repo)
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status="Needs scoring", company="Acme", role="ML Engineer",
                                                created_at="2026-12-01T06:00:00Z"))
    return harness


def runs(h, clock, n, hours=50):
    for _ in range(n):
        clock.advance(hours=hours)
        h.execute(h.new_run())


def history(engine):
    with engine.connect() as conn:
        return [(e.source, e.from_status, e.to_status, e.note) for e in conn.execute(
            select(tables.status_events).order_by(tables.status_events.c.id))]


def status(engine):
    with engine.connect() as conn:
        return conn.execute(select(tables.jobs.c.status)).scalar_one()


@pytest.mark.parametrize(("code", "calls", "why"), [
    ("bad_output", 3, "the posting could not be scored"),
    ("timeout", 6, "the AI provider gave no answer in time (6 of 6 attempts)"),
])
@pytest.mark.parametrize("step", ["triage", "evaluate"])
def test_an_exhausted_job_is_parked_with_its_reason(h, engine, clock, step, code, calls, why):
    h.scorer.fail[step] = code
    runs(h, clock, 9)
    assert h.scorer.calls[step] == calls and status(engine) == "Below threshold"
    source, _, to_status, note = history(engine)[-1]
    assert (source, to_status) == ("system", "Below threshold") and why in note
    assert note.startswith("triage failed" if step == "triage" else "evaluation failed")


@pytest.mark.parametrize("step", ["triage", "evaluate"])
def test_a_job_the_user_sends_back_gets_fresh_attempts_and_can_finish(h, engine, clock, step):
    h.scorer.fail[step] = "bad_output"
    runs(h, clock, 5)
    assert h.scorer.calls[step] == 3
    clock.advance(hours=1)
    assert h.svc.jobs.set_status("J-0001", "Needs scoring", "user")
    runs(h, clock, 5)
    assert h.scorer.calls[step] == 6 and status(engine) == "Below threshold"  # a second full bound, then parked again
    clock.advance(hours=1)
    h.svc.jobs.set_status("J-0001", "Needs scoring", "user")
    h.scorer.fail[step] = None
    before = h.scorer.calls["evaluate"]
    runs(h, clock, 2)
    assert status(engine) == "Queued" and h.scorer.calls["evaluate"] == before + 1
    with engine.connect() as conn:  # nothing was erased to get there
        failed = conn.execute(select(func.count()).select_from(tables.run_steps).where(
            tables.run_steps.c.name == step, tables.run_steps.c.status == "failed")).scalar_one()
    assert failed == 6 and [e[0] for e in history(engine)].count("user") == 2


def test_a_system_status_change_does_not_reset_the_attempts(h, engine, clock):
    h.scorer.fail["triage"] = "bad_output"
    runs(h, clock, 5)
    clock.advance(hours=1)
    h.svc.jobs.set_status("J-0001", "Needs scoring", "system")
    runs(h, clock, 1)
    assert h.scorer.calls["triage"] == 3 and status(engine) == "Below threshold"


def test_an_evaluated_job_sent_back_is_evaluated_again_even_if_the_run_stops_in_between(h, engine, clock):
    runs(h, clock, 1)
    assert h.scorer.calls["evaluate"] == 1
    clock.advance(hours=1)
    h.svc.jobs.set_status("J-0001", "Needs scoring", "user")
    h.svc.jobs.set_status("J-0001", "Queued", "system")  # triaged, then the run died before evaluate
    runs(h, clock, 2)
    assert h.scorer.calls["evaluate"] == 2


def test_a_failed_step_without_a_code_still_counts(engine, clock):
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0002", status="Queued", created_at="2026-12-01T06:00:00Z"))
        for n in (1, 2, 3):
            conn.execute(insert(tables.runs).values(id=n, trigger="manual", status="partial", started_at="2026-12-01T06:00:00Z"))
            conn.execute(insert(tables.run_steps).values(run_id=n, name="evaluate", job_id="J-0002", kind="job", status="failed",
                                                         started_at="2026-12-01T06:00:00Z"))
    assert SqlPipelineReads(engine).jobs_needing_evaluation(5, clock.now()) == []
