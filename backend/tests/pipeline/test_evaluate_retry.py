"""A Queued job whose evaluate step failed (or never ran) is picked up again by a later run, within bounds."""
import pytest
from sqlalchemy import select

from contracts import tables
from contracts.ports import LLMError
from tests.pipeline.harness import make_harness


class EvalScorer:
    """WP6's FakeScorer, except evaluate can be made to raise."""

    def __init__(self, inner):
        self.inner = inner
        self.error: LLMError | Exception | None = None
        self.attempts: list[str] = []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def triage(self, job_id):
        return await self.inner.triage(job_id)

    async def evaluate(self, job_id):
        self.attempts.append(job_id)
        if self.error is not None:
            raise self.error
        return await self.inner.evaluate(job_id)


@pytest.fixture
def h(engine, clock, tmp_path):
    harness = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    harness.scorer = harness.svc.scorer = EvalScorer(harness.scorer)
    return harness


def run_once(h, clock, hours=2):
    clock.advance(hours=hours)
    run = h.new_run()
    h.execute(run)
    return run


def failed_evaluations(engine):
    with engine.connect() as conn:
        return conn.execute(select(tables.run_steps.c.error_code).where(
            tables.run_steps.c.name == "evaluate", tables.run_steps.c.status == "failed")).scalars().all()


def test_a_queued_job_that_never_triaged_in_this_run_is_evaluated(h, clock):
    h.jobs.add_job("J-0001", status="Queued")
    run_once(h, clock)
    assert h.scorer.attempts == ["J-0001"]


def test_a_failed_evaluation_is_retried_by_the_next_run_and_then_never_again_once_it_succeeded(h, clock):
    h.jobs.add_job("J-0001")
    h.scorer.error = LLMError("bad_output", "x")
    run_once(h, clock)
    assert h.scorer.attempts == ["J-0001"] * 3 or h.scorer.attempts == ["J-0001"]  # step attempts of the failing run
    before = len(h.scorer.attempts)
    h.scorer.error = None
    run_once(h, clock)
    assert len(h.scorer.attempts) == before + 1
    run_once(h, clock)
    assert len(h.scorer.attempts) == before + 1  # evaluated once: not planned again


def test_repeated_failures_stop_after_the_bound(h, clock, engine):
    h.jobs.add_job("J-0001", status="Queued")
    h.scorer.error = ValueError("poison")
    for _ in range(8):
        run_once(h, clock, hours=48)
    assert len(failed_evaluations(engine)) == 3  # three counted failures, then the job is left alone


def test_the_retry_waits_for_a_backoff_after_a_failure(h, clock):
    h.jobs.add_job("J-0001", status="Queued")
    h.scorer.error = LLMError("bad_output", "x")
    run_once(h, clock)
    seen = len(h.scorer.attempts)
    run_once(h, clock, hours=0)  # the very next run, no time passed
    assert len(h.scorer.attempts) == seen
    run_once(h, clock, hours=3)
    assert len(h.scorer.attempts) > seen


def test_rate_limits_and_other_transient_errors_never_count_toward_the_bound(h, clock, engine):
    h.jobs.add_job("J-0001", status="Queued")
    h.scorer.error = LLMError("rate_limited", "429")
    for _ in range(6):
        run_once(h, clock, hours=0)
    assert len(failed_evaluations(engine)) >= 6
    h.scorer.error = None
    run_once(h, clock, hours=0)
    assert h.scorer.attempts[-1] == "J-0001" and h.scorer.inner.evaluated == ["J-0001"]


@pytest.mark.parametrize("status", ["Below threshold", "Ready to review", "Applied", "Skipped", "Interview",
                                    "Rejected", "Offer"])
def test_only_queued_jobs_are_evaluated(h, clock, status):
    h.jobs.add_job("J-0001", status=status)
    run_once(h, clock)
    assert h.scorer.attempts == []


def status_and_note(engine):
    with engine.connect() as conn:
        status = conn.execute(select(tables.jobs.c.status)).scalar()
        notes = conn.execute(select(tables.status_events.c.note).order_by(tables.status_events.c.id)).scalars().all()
    return status, notes[-1] if notes else None


def test_a_job_whose_evaluation_keeps_failing_is_parked_with_the_reason(h, clock, engine):
    h.jobs.add_job("J-0001", status="Queued")
    h.scorer.error = ValueError("poison")
    for _ in range(3):
        run_once(h, clock, hours=48)
        assert status_and_note(engine)[0] == "Queued"  # still being retried
    run_once(h, clock, hours=48)
    status, note = status_and_note(engine)
    assert status == "Below threshold" and "evaluation failed repeatedly" in note


def test_a_job_that_was_evaluated_or_only_hit_rate_limits_is_never_parked(h, clock, engine):
    h.jobs.add_job("J-0001", status="Queued")
    h.scorer.error = LLMError("rate_limited", "429")
    for _ in range(5):
        run_once(h, clock, hours=0)
    h.scorer.error = None
    for _ in range(3):
        run_once(h, clock, hours=48)
    assert status_and_note(engine)[0] == "Queued" and h.scorer.inner.evaluated == ["J-0001"]
