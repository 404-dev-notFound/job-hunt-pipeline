"""The scan step against a scripted scanner and a real database: postings in the inbox, health kept, 429 forgiven."""
import json
from pathlib import Path

import pytest
from sqlalchemy import func, insert, select

from contracts import tables
from contracts.models import parse_scanner_line
from jhp.sources.scan_step import SourceScanStage
from jhp.sources.scanner_client import ScannerError
from jhp.sources.sinks import InboxSink, NetworkLogSink
from jhp.sources.health import AUTO_DISABLE_AFTER, is_outage
from jhp.sources.store import SourcesStore

FIXTURE_LINES = [json.loads(line) for line in
                 (Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "scanner_stream.ndjson").read_text("utf-8").splitlines() if line.strip()]


def job_line(source_id, url="https://jobs.example.com/acme/openings/1042"):
    base = next(item for item in FIXTURE_LINES if item["type"] == "job")
    return parse_scanner_line(json.dumps({**base, "source_id": source_id, "job": {**base["job"], "url": url}}))


def result(source_id, status, count=1, **more):
    return parse_scanner_line(json.dumps({"type": "source_result", "source_id": source_id, "status": status, "count": count,
                                          "elapsed_ms": 10, **more}))


def net(host="jobs.example.com"):
    return parse_scanner_line(json.dumps({"type": "net", "host": host, "purpose": "job_source", "status": "200", "bytes": 10}))


class Scripted:
    def __init__(self, lines, error=None):
        self.lines, self.error, self.requests = lines, error, []

    def scan(self, request):
        self.requests.append(request)
        yield from self.lines
        if self.error:
            raise self.error


def add_source(engine, name, **over):
    row = dict(scope="seed", seed_id=name, name=name, kind="ats_api", provider="greenhouse", tier=1, enabled=1, user_modified=0,
               retired=0, fail_count=0, config=json.dumps({"entry": {"slug": name}, "location_policy": "standard"}))
    row.update(over)
    with engine.begin() as conn:
        return conn.execute(insert(tables.sources).values(**row)).inserted_primary_key[0]


def stage(engine, scanner):
    return SourceScanStage(scanner, SourcesStore(engine), InboxSink(engine), NetworkLogSink(engine))


def count(engine, table):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar()


def test_postings_land_in_the_inbox_once_even_when_reported_again(engine):
    a = add_source(engine, "alpha")
    scanner = Scripted([job_line(a), job_line(a, "https://jobs.example.com/acme/openings/2"), net(), result(a, "reachable", 2)])
    summary = stage(engine, scanner).run(1)
    assert (summary.postings, summary.sources_ok, summary.sources_failed) == (2, 1, 0)
    assert count(engine, tables.inbox) == 2
    with engine.connect() as conn:
        assert conn.execute(select(tables.inbox.c.origin).limit(1)).scalar() == "scanner"
        host = conn.execute(select(tables.network_log.c.host, tables.network_log.c.component)).one()
    assert tuple(host) == ("jobs.example.com", "scanner")
    stage(engine, Scripted([job_line(a), result(a, "reachable", 1)])).run(2)
    assert count(engine, tables.inbox) == 2  # same URL: not queued twice
    with engine.connect() as conn:
        assert conn.execute(select(tables.scan_cycles.c.postings_new).order_by(tables.scan_cycles.c.id)).scalars().all() == [2, 0]


def test_the_request_carries_only_enabled_sources_and_a_cycle_is_recorded(engine):
    on = add_source(engine, "on")
    add_source(engine, "off", enabled=0)
    add_source(engine, "gone", retired=1)
    scanner = Scripted([result(on, "empty", 0)])
    stage(engine, scanner).run(7)
    assert [s.source_id for s in scanner.requests[0].sources] == [on]
    with engine.connect() as conn:
        cycle = conn.execute(select(tables.scan_cycles)).one()
    assert (cycle.run_id, cycle.sources_total, cycle.sources_ok, cycle.postings_new) == (7, 1, 1, 0) and cycle.finished_at


def test_rate_limited_sources_are_not_failures_but_broken_ones_are_counted_and_listed(engine):
    slow, bad, fine = add_source(engine, "slow", fail_count=1), add_source(engine, "bad"), add_source(engine, "fine")
    summary = stage(engine, Scripted([result(slow, "rate_limited"), result(bad, "network", 0), result(fine, "reachable")])).run(1)
    assert (summary.sources_ok, summary.sources_failed) == (2, 1)
    assert any("rate limited" in n for n in summary.notes)
    with engine.connect() as conn:
        counts = {r.name: r.fail_count for r in conn.execute(select(tables.sources.c.name, tables.sources.c.fail_count))}
        failed = json.loads(conn.execute(select(tables.scan_cycles.c.sources_failed)).scalar())
    assert counts == {"slow": 1, "bad": 1, "fine": 0}
    assert failed == [{"source_id": str(bad), "status": "network"}]


def test_a_source_that_keeps_failing_is_switched_off_with_the_reason_in_the_event_log(engine):
    bad = add_source(engine, "bad")
    for run in range(AUTO_DISABLE_AFTER):
        stage(engine, Scripted([result(bad, "slug_gone", 0)])).run(run)
    with engine.connect() as conn:
        assert conn.execute(select(tables.sources.c.enabled).where(tables.sources.c.id == bad)).scalar() == 0
        meta = conn.execute(select(tables.event_log.c.meta).where(tables.event_log.c.action == "source.auto_disabled")).scalar()
    assert json.loads(meta)["status"] == "slug_gone"
    quiet = Scripted([])
    assert stage(engine, quiet).run(99).notes == ("scan: no enabled sources",) and quiet.requests == []


def test_an_unreachable_scanner_fails_the_step_but_closes_the_cycle(engine):
    add_source(engine, "alpha")
    with pytest.raises(ScannerError):
        stage(engine, Scripted([], ScannerError("scanner unreachable (ConnectError)"))).run(3)
    with engine.connect() as conn:
        assert conn.execute(select(tables.scan_cycles.c.finished_at)).scalar()


def test_one_bad_posting_or_a_failing_netlog_never_stops_the_scan(engine):
    a = add_source(engine, "alpha")

    class Broken:
        def add(self, posting):
            raise ValueError("bad posting")

    class DeadLog:
        def record(self, *args):
            raise RuntimeError("db is busy")

    step = SourceScanStage(Scripted([net(), job_line(a), result(a, "reachable")]), SourcesStore(engine), Broken(), DeadLog())
    summary = step.run(1)
    assert (summary.postings, summary.skipped_lines, summary.sources_ok) == (0, 1, 1)


def test_a_result_for_a_source_that_was_not_asked_about_is_ignored(engine):
    """A compromised scanner must not be able to switch off sources it was never sent."""
    asked, off = add_source(engine, "asked"), add_source(engine, "off", enabled=0, fail_count=4)
    summary = stage(engine, Scripted([result(asked, "reachable"), result(off, "server", 0), result(999_999, "server", 0)])).run(1)
    assert (summary.sources_ok, summary.sources_failed, summary.skipped_lines) == (1, 0, 2)
    assert SourcesStore(engine).get(off).fail_count == 4


def test_only_the_first_result_of_a_source_counts_in_one_scan(engine):
    bad = add_source(engine, "bad")
    summary = stage(engine, Scripted([result(bad, "server", 0)] * 20)).run(1)
    source = SourcesStore(engine).get(bad)
    assert source.fail_count == 1 and source.enabled and (summary.sources_failed, summary.skipped_lines) == (1, 19)


def test_one_scan_lands_at_most_five_thousand_postings(engine):
    a = add_source(engine, "alpha")
    landed = []

    class Memory:
        def add(self, posting):
            landed.append(posting.url)
            return True

    lines = (job_line(a, f"https://jobs.example.com/acme/openings/{n}") for n in range(5003))
    summary = SourceScanStage(Scripted(lines), SourcesStore(engine), Memory()).run(1)
    assert len(landed) == summary.postings == 5000 and summary.skipped_lines == 3


def test_known_postings_do_not_use_up_the_cap_and_reaching_it_is_reported(engine, monkeypatch):
    monkeypatch.setattr("jhp.sources.scan_step.MAX_POSTINGS_PER_SCAN", 2)
    a = add_source(engine, "alpha")

    def lines(*numbers):
        return [job_line(a, f"https://jobs.example.com/acme/openings/{n}") for n in numbers] + [result(a, "reachable")]

    first = stage(engine, Scripted(lines(1, 2, 3, 4))).run(1)
    assert (first.postings, first.skipped_lines) == (2, 2) and any("stopped at 2 new postings" in n for n in first.notes)
    second = stage(engine, Scripted(lines(1, 2, 3, 4))).run(2)  # 1 and 2 are known: 3 and 4 get their turn
    assert (second.postings, second.skipped_lines) == (4, 0) and count(engine, tables.inbox) == 4


def test_sources_that_were_not_read_to_the_end_are_named(engine):
    ids = [add_source(engine, f"s{n}", config=json.dumps({"entry": {"name": f"Employer {n}"}, "location_policy": "standard"})) for n in range(6)]
    summary = stage(engine, Scripted([result(i, "partial") for i in ids])).run(1)
    assert summary.notes == ("scan: 6 source(s) list more postings than were read (Employer 0, Employer 1, Employer 2, Employer 3 and 2 more)",)
    assert (summary.sources_ok, summary.sources_failed) == (6, 0)


def fail_counts(engine):
    with engine.connect() as conn:
        return dict(conn.execute(select(tables.sources.c.name, tables.sources.c.fail_count)).all())


def test_an_outage_is_not_held_against_any_source_and_is_named_in_the_run_note(engine):
    """The shape of a real night: 148 sources, 62 answered, 78 timeouts, 4 network errors, 3 unreadable robots.txt, 1 gone."""
    ids = [add_source(engine, f"s{n}", fail_count=4 if n >= 140 else 0) for n in range(148)]
    statuses = ["reachable"] * 62 + ["timeout"] * 78 + ["network"] * 4 + ["robots_disallowed"] * 3 + ["slug_gone"]
    summary = stage(engine, Scripted([result(i, s) for i, s in zip(ids, statuses, strict=True)])).run(4)
    assert (summary.sources_ok, summary.sources_failed) == (62, 86)
    assert any("86 source(s) failed together" in note for note in summary.notes)
    counts = fail_counts(engine)
    assert all(counts[f"s{n}"] == (4 if n >= 140 else 0) for n in range(148))
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(tables.sources).where(tables.sources.c.enabled == 0)).scalar() == 0
        assert len(json.loads(conn.execute(select(tables.scan_cycles.c.sources_failed)).scalar())) == 86, "the cycle still tells"


def test_the_usual_dozen_of_broken_sources_is_not_an_outage(engine):
    ids = [add_source(engine, f"s{n}") for n in range(148)]
    statuses = ["reachable"] * 136 + ["timeout"] * 2 + ["network"] * 2 + ["robots_disallowed"] * 4 + ["slug_gone"] * 3 + ["blocked"]
    summary = stage(engine, Scripted([result(i, s) for i, s in zip(ids, statuses, strict=True)])).run(5)
    assert not any("failed together" in note for note in summary.notes) and sum(fail_counts(engine).values()) == 12


@pytest.mark.parametrize(("statuses", "outage"), [
    ([], False), (["network"], False), (["network"] * 2, False), (["network"] * 3, True), (["timeout"] * 3 + ["reachable"] * 7, True),
    (["timeout"] * 3 + ["reachable"] * 8, False), (["server"] * 9, False), (["slug_gone"] * 9, False)])
def test_what_counts_as_an_outage(statuses, outage):
    assert is_outage(statuses) is outage


def test_failures_seen_before_the_scanner_died_are_still_recorded(engine):
    a, b = add_source(engine, "a"), add_source(engine, "b")
    with pytest.raises(ScannerError):
        stage(engine, Scripted([result(a, "slug_gone"), result(b, "reachable")], ScannerError("gone"))).run(7)
    assert fail_counts(engine) == {"a": 1, "b": 0}


def test_a_permanent_switch_off_is_named_in_the_run_note(engine):
    bad = add_source(engine, "bad", fail_count=AUTO_DISABLE_AFTER - 1)
    assert any("1 source(s) switched off" in note for note in stage(engine, Scripted([result(bad, "slug_gone")])).run(8).notes)


def named(name):
    return json.dumps({"entry": {"name": name}, "location_policy": "standard"})


def test_the_note_says_how_much_was_read_and_why_it_stopped(engine):
    a = add_source(engine, "alpha", config=named("Alpha"))
    line = result(a, "partial", 3, truncated=True, truncation_reason="request-budget", pages_read=150, postings_found=1500)
    summary = stage(engine, Scripted([line])).run(1)
    assert summary.notes == ("scan: 1 source(s) list more postings than were read (Alpha: 1500 read, request-budget)",)


def test_a_source_the_scan_never_got_to_is_named_and_not_counted_as_broken(engine):
    late = add_source(engine, "late", fail_count=AUTO_DISABLE_AFTER - 1, config=named("Late"))
    slow = add_source(engine, "slow", config=named("Slow"))
    lines = [result(late, "timeout", 0, truncated=True, truncation_reason="run-budget"),
             result(slow, "timeout", 0, truncated=True, truncation_reason="time-budget")]
    summary = stage(engine, Scripted(lines)).run(1)
    assert "scan: ran out of time or requests before 1 source(s) (Late)" in summary.notes
    assert any("(Slow: 0 read, time-budget)" in note for note in summary.notes)
    assert summary.sources_failed == 1
    store = SourcesStore(engine)
    assert store.get(late).enabled and store.get(late).fail_count == AUTO_DISABLE_AFTER - 1
    assert store.get(slow).fail_count == 1


def test_whole_boards_are_asked_for(engine):
    a = add_source(engine, "alpha")
    scanner = Scripted([result(a, "empty", 0)])
    stage(engine, scanner).run(1)
    assert scanner.requests[0].sources[0].max_pages is None
