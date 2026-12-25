"""Jobs waiting in backoff must not fill the candidate window: a fresh job is planned however many of them there are."""
import pytest
from sqlalchemy import insert

from contracts import tables
from jhp.pipeline.clock import to_iso
from jhp.pipeline.reads import CANDIDATE_FACTOR, SqlPipelineReads

CAP = 5
WAITING = CAP * CANDIDATE_FACTOR + 1


def add_job(conn, number, status, created):
    conn.execute(insert(tables.jobs).values(job_id=f"J-{number:04d}", status=status, created_at=created, company="Acme Example", role="Engineer"))


@pytest.mark.parametrize("step,status", [("evaluate", "Queued"), ("triage", "Needs scoring")])
def test_a_fresh_job_is_planned_although_older_jobs_in_backoff_fill_the_window(engine, clock, step, status):
    now = clock.now()
    with engine.begin() as conn:
        conn.execute(insert(tables.runs).values(id=1, trigger="manual", status="succeeded"))
        for number in range(1, WAITING + 1):
            add_job(conn, number, status, "2026-12-01T00:00:00Z")
            conn.execute(insert(tables.run_steps).values(run_id=1, name=step, kind="job", job_id=f"J-{number:04d}", status="failed", attempts=1,
                                                         error_code="bad_output", started_at=to_iso(now), finished_at=to_iso(now)))
        add_job(conn, 9001, status, "2026-12-08T00:00:00Z")
        add_job(conn, 9002, status, "2026-12-07T00:00:00Z")
    reads = SqlPipelineReads(engine)
    plan = reads.jobs_needing_evaluation if step == "evaluate" else reads.jobs_needing_scoring
    assert plan(CAP, now) == ["J-9002", "J-9001"]  # the fresh ones, oldest first; nobody else is due yet
    clock.advance(hours=72)
    later = plan(CAP, clock.now())
    assert later[:2] == ["J-9002", "J-9001"] and len(later) == CAP  # the waiting ones are due again and fill the rest
