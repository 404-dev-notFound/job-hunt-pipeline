"""`python -m jhp.cv.regenerate`: new CV files for jobs prepared by an older version."""
import asyncio

import pytest
from contracts import tables
from contracts.ports import LLMError

from jhp.cv.regenerate import main, prepared_jobs, regenerate
from tests.cv.test_builder_generated import good_reply, pipeline, world

__all__ = ["world"]


def add_jobs(engine):
    rows = [("J-0042", "Ready to review", "2026-12-01"), ("J-0043", "Applied", "2026-12-01"), ("J-0044", "Queued", None)]
    with engine.begin() as conn:
        for job_id, status, prepared in rows:
            conn.execute(tables.jobs.insert().values(job_id=job_id, company="Contoso", role="Engineer", status=status, prepared_at=prepared,
                                                     created_at="2026-12-01T00:00:00+00:00"))


def test_only_prepared_jobs_the_user_has_not_acted_on(world):
    engine = world["facts"]._engine
    add_jobs(engine)
    assert prepared_jobs(engine) == ["J-0042"]  # an application already sent keeps the CV it was sent with


def test_default_makes_the_pdf_without_the_ai_and_tailor_uses_it(world):
    pipe = pipeline(world, good_reply)
    [row] = asyncio.run(regenerate(pipe, ["J-0042"], tailor=False))
    assert row.pdf and row.flag == "base_used" and pipe.llm.requests == []
    [row] = asyncio.run(regenerate(pipe, ["J-0042"], tailor=True))
    assert row.pdf and row.flag == "tailored" and len(pipe.llm.requests) == 1


def test_a_failing_job_does_not_stop_the_rest_but_a_stopped_budget_does(world):
    pipe = pipeline(world, good_reply)
    rows = asyncio.run(regenerate(pipe, ["J-9999", "J-0042"], tailor=False))
    assert [r.flag for r in rows] == ["failed: LookupError", "base_used"]
    stopped = pipeline(world, LLMError("budget_stopped"))
    assert [r.flag for r in asyncio.run(regenerate(stopped, ["J-0042", "J-0042"], tailor=True))] == ["failed: budget_stopped"]


def test_command_line(world, capsys):
    engine = world["facts"]._engine
    add_jobs(engine)
    pipe, refreshed = pipeline(world, good_reply), []

    def wired():
        return engine, pipe, refreshed.append

    assert main([], wire=wired) == 0
    assert refreshed == ["J-0042"]
    out = capsys.readouterr().out
    assert "J-0042" in out and "PDF" in out and "Alex" not in out
    assert main(["--job", "J-0043"], wire=wired) == 1  # Applied: refused
    with pytest.raises(SystemExit):
        main(["--job", "nonsense; rm"], wire=wired)
