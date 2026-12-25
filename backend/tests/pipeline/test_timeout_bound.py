"""Timeouts have their own, gentler bound than unusable answers: a slow provider must not park good jobs within hours, and
a job that is given up on always says so in its status history."""
import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.pipeline.reads import (
    MAX_EVALUATE_FAILURES, MAX_FAILED_ATTEMPTS, TIMEOUT_BACKOFF_BASE, SqlPipelineReads,
)

QUEUE = {"triage": "Needs scoring", "evaluate": "Queued"}


def seed(engine, clock, step, codes, hours_ago=1000.0, crashed=0):
    """One job with one finished run per failure code (and `crashed` runs that died in the step)."""
    from datetime import timedelta

    from jhp.pipeline.clock import to_iso
    at = to_iso(clock.now() - timedelta(hours=hours_ago))
    with engine.begin() as conn:
        conn.execute(insert(tables.jobs).values(job_id="J-0001", status=QUEUE[step], created_at="2026-12-01T06:00:00Z"))
        for n, code in enumerate([*codes, *[None] * crashed], start=1):
            conn.execute(insert(tables.runs).values(id=n, trigger="manual", status="partial", started_at=at))
            conn.execute(insert(tables.run_steps).values(
                run_id=n, name=step, job_id="J-0001", kind="job", started_at=at, status="failed" if code else "running",
                error_code=code, finished_at=at if code else None))


def due(engine, clock, step):
    reads = SqlPipelineReads(engine)
    pick = reads.jobs_needing_scoring if step == "triage" else reads.jobs_needing_evaluation
    return pick(5, clock.now()) == ["J-0001"]


def exhausted(engine, step):
    reads = SqlPipelineReads(engine)
    return [e.job_id for e in reads.jobs_exhausted(step, 10)] == ["J-0001"]


@pytest.mark.parametrize("step", ["triage", "evaluate"])
def test_three_timeouts_do_not_park_a_job_but_three_unusable_answers_do(engine, clock, step):
    seed(engine, clock, step, ["timeout"] * 3)
    assert due(engine, clock, step) and not exhausted(engine, step)
    with engine.begin() as conn:
        conn.execute(tables.run_steps.update().values(error_code="bad_output"))
    assert not due(engine, clock, step) and exhausted(engine, step)


@pytest.mark.parametrize("step", ["triage", "evaluate"])
@pytest.mark.parametrize(("codes", "crashed", "parked"), [
    (["timeout"] * (MAX_FAILED_ATTEMPTS - 1), 0, False),
    (["timeout"] * MAX_FAILED_ATTEMPTS, 0, True),
    (["timeout"] * (MAX_FAILED_ATTEMPTS - 2) + ["bad_output"], 0, False),
    (["timeout"] * (MAX_FAILED_ATTEMPTS - 2) + ["bad_output"] * 2, 0, True),  # both kinds together share the total bound
    (["bad_output"] * (MAX_EVALUATE_FAILURES - 1), 0, False),
    ([], MAX_FAILED_ATTEMPTS - 1, False),  # a run killed mid-call is as uninformative as a timeout
    ([], MAX_FAILED_ATTEMPTS, True),
    (["rate_limited"] * 20, 0, False),
])
def test_the_two_bounds(engine, clock, step, codes, crashed, parked):
    seed(engine, clock, step, codes, crashed=crashed)
    assert exhausted(engine, step) is parked and due(engine, clock, step) is not parked


@pytest.mark.parametrize(("codes", "hours", "is_due"), [
    (["timeout"], 3.9, False), (["timeout"], 4.0, True), (["timeout"] * 2, 7.9, False), (["timeout"] * 2, 8.0, True),
    (["timeout"] * 5, 47.9, False), (["timeout"] * 5, 48.0, True),  # capped at two days
    (["bad_output"], 0.9, False), (["bad_output"], 1.0, True),  # unusable answers keep their one-hour start
])
def test_a_timeout_waits_longer_than_an_unusable_answer(engine, clock, codes, hours, is_due):
    assert TIMEOUT_BACKOFF_BASE.total_seconds() == 4 * 3600
    seed(engine, clock, "evaluate", codes, hours_ago=hours)
    assert due(engine, clock, "evaluate") is is_due


def test_the_reason_says_what_happened(engine, clock):
    seed(engine, clock, "triage", ["timeout"] * 5 + ["bad_output"])
    found = SqlPipelineReads(engine).jobs_exhausted("triage", 10)[0]
    assert (found.unusable, found.no_answer) == (1, 5)
