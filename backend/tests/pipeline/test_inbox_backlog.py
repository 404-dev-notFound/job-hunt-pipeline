"""The inbox is worked off completely, whatever its size, and rows that keep failing never hold up the others."""
from datetime import timedelta

import pytest
from sqlalchemy import event, func, insert, select, update

from contracts import tables
from contracts.models import NormalizedPosting, Profile, inbox_payload_json
from jhp.domain.ingest import SqlIngestService
from jhp.integrations.postings import client_id_for
from jhp.pipeline import discover
from jhp.sources.sinks import InboxSink
from tests.domain.fakes import FakeJobsRepo
from tests.pipeline.harness import make_harness
from tests.sources.test_describe import BLANK

ROLE = "Machine Learning Engineer"


def posting(n, title="Pastry Chef"):
    return NormalizedPosting(origin="scanner", source_id=n % 7, source_label="x", title=title, company=f"Company {n % 50}",
                             url=f"https://jobs.example.com/{n}", location="Dubai", description_text="", **BLANK)


def queue(engine, postings):
    with engine.begin() as conn:
        conn.execute(insert(tables.inbox), [dict(client_id=client_id_for("scanner", p.url), origin="scanner", source_id=p.source_id,
                                                 payload=inbox_payload_json(p), received_at="2026-12-09T06:00:00Z") for p in postings])


@pytest.fixture
def world(engine, clock, tmp_path):
    event.listen(engine, "connect", lambda raw, _record: raw.execute("PRAGMA synchronous=OFF"))  # speed only
    engine.dispose()
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=0)
    h.svc.ingest = SqlIngestService(engine, FakeJobsRepo(engine), lambda: Profile(target_titles=[ROLE], target_locations=["Dubai"]), clock)
    return h


def run(h):
    started = h.new_run()
    h.execute(started)
    return h.store.get_run(started.id)


def waiting(engine):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(tables.inbox).where(tables.inbox.c.processed_at.is_(None))).scalar_one()


def test_five_thousand_rows_are_finished_in_one_run_and_the_next_scan_adds_only_new_ones(world, engine, clock):
    first = [posting(n) for n in range(4999)] + [posting(4999, ROLE)]  # the match is the very last row
    queue(engine, first)
    done = run(world)
    assert (done.counts["new"], done.counts["rejected"], done.counts["inbox_left"]) == (1, 4999, 0)
    assert "inbox left" not in (done.notes or "")
    sink = InboxSink(engine, clock)
    assert [sink.add(p) for p in (first[0], first[-1], posting(5000, ROLE))] == [False, False, True]
    clock.advance(hours=4)
    done = run(world)
    assert (done.counts["new"], done.counts["rejected"], waiting(engine)) == (1, 0, 0)


def test_what_does_not_fit_the_time_limit_is_reported_and_continued(world, engine, clock, monkeypatch):
    monkeypatch.setattr(discover, "INGEST_TIME_BUDGET", timedelta(seconds=90))
    queue(engine, [posting(n) for n in range(450)])
    process = world.svc.ingest.process_inbox

    def slow(limit):
        clock.advance(seconds=60)
        return process(limit)

    world.svc.ingest.process_inbox = slow
    done = run(world)
    assert done.counts["inbox_left"] == 250 and "inbox left: 250" in done.notes
    run(world)
    assert run(world).counts["inbox_left"] == 0


def test_a_hundred_failing_rows_do_not_hide_the_good_ones_behind_them(world, engine):
    queue(engine, [posting(n, ROLE) for n in range(100)] + [posting(200, ROLE)])
    ingest = world.svc.ingest.ingest

    def picky(p):
        if p.url != "https://jobs.example.com/200":
            raise RuntimeError("bad row")
        return ingest(p)

    world.svc.ingest.ingest = picky
    assert run(world).counts["new"] == 1


def test_rows_that_failed_before_come_after_the_untried_ones(world, engine, clock):
    queue(engine, [posting(n) for n in range(4)])
    with engine.begin() as conn:
        conn.execute(update(tables.inbox).where(tables.inbox.c.id == 1).values(result='{"status":"retry","attempts":1}'))
    assert world.svc.ingest.inbox.pending_ids(3, clock.now()) == [2, 3, 4]
    assert world.svc.ingest.inbox.pending_ids(9, clock.now()) == [2, 3, 4, 1]
    assert (world.svc.reads.inbox_left(), world.svc.reads.inbox_left(untried_only=True)) == (4, 3)
