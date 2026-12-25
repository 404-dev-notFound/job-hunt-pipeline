"""The cover letter step follows the profile, and `python -m jhp.drafts.redraft` rewrites drafts without scoring again."""
import asyncio

import pytest
from contracts import tables
from contracts.ports import LLMError
from sqlalchemy import select

from jhp.drafts import redraft as cli
from jhp.drafts.service import DraftError
from tests.pipeline.harness import make_harness


@pytest.fixture
def ran(engine, clock, tmp_path):
    def go(**profile):
        h = make_harness(engine, clock, tmp_path, max_prepare_per_run=1, **profile)
        h.jobs.add_job("J-0001")
        run = h.new_run()
        assert h.execute(run) == "succeeded"
        return h
    return go


def rows(h, table, **where):
    with h.svc.engine.connect() as conn:
        return conn.execute(select(table).where(*(table.c[k] == v for k, v in where.items()))).all()


def test_no_cover_letter_unless_the_profile_asks_for_one(ran):
    h = ran()
    (step,) = rows(h, tables.run_steps, name="cover")
    assert h.drafts.covers == [] and (step.status, step.error_code) == ("skipped", "cover_off")


def test_a_failed_cover_letter_does_not_hold_the_job_back(engine, clock, tmp_path):
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=1, cover_letters_enabled=True)
    h.jobs.add_job("J-0001")
    h.drafts.cover_error = DraftError("all_rejected", "the cover letter failed the fact check")
    assert h.execute(h.new_run()) == "partial"  # the run says that something failed; the job is ready all the same
    assert len(h.drafts.covers) == 1 and len(rows(h, tables.jobs, status="Ready to review")) == 1


def test_redraft_writes_the_drafts_and_the_launch_page_and_nothing_else(ran):
    h = ran(cover_letters_enabled=True)
    (job,) = rows(h, tables.jobs, status="Ready to review")
    scores, built, events = len(rows(h, tables.job_scores)), len(h.cv.built), len(rows(h, tables.status_events))
    page = h.workspace / job.folder / "launch.html"
    page.unlink()
    ok, line = asyncio.run(cli.redraft(h.svc, job.job_id))
    assert ok and line == f"{job.job_id}: answers written, cover letter written, launch page refreshed"
    assert h.drafts.answered == [job.job_id] * 2 and page.is_file()
    assert (len(rows(h, tables.job_scores)), len(h.cv.built), len(rows(h, tables.status_events))) == (scores, built, events)
    assert rows(h, tables.jobs, job_id=job.job_id) == [job]


def test_redraft_reports_codes(ran, capsys):
    h = ran(cover_letters_enabled=True)
    (job,) = rows(h, tables.jobs, status="Ready to review")
    h.drafts.cover_error = LLMError("overloaded")
    assert asyncio.run(cli._all(h.svc, [job.job_id, "J-9999"])) is False
    out = capsys.readouterr().out
    assert "cover letter not written (overloaded)" in out and "J-9999: unknown job" in out


def test_the_command_line(monkeypatch, tmp_path, capsys):
    seen = []

    async def record(svc, job_ids):
        seen.append((svc, list(job_ids)))
        return True
    monkeypatch.setenv("JHP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "_all", record)
    monkeypatch.setattr("jhp.wiring.build_services", lambda engine: "services")
    assert cli.main(["J-0001", "J-0002"]) == 0 and seen == [("services", ["J-0001", "J-0002"])]
    monkeypatch.setattr("jhp.wiring.build_services", lambda engine: None)
    assert cli.main(["J-0001"]) == 1 and "not set up" in capsys.readouterr().out
