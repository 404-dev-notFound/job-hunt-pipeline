"""Per-source history of each scan: one row per source, live, kept for the newest scans only."""
import pytest
from sqlalchemy import insert, select

from contracts import tables
from contracts.models import SourceResultLine
from jhp.sources.results import ScannedSource, ScanResultsStore
from jhp.sources.scan_step import SourceScanStage
from jhp.sources.scanner_client import ScannerError
from jhp.sources.sinks import InboxSink, NetworkLogSink
from jhp.sources.store import SourcesStore
from tests.sources.test_scan_step import Scripted, add_source, job_line

R = tables.scan_source_results


def answer(source_id, status, count=0, **over):
    return SourceResultLine(type="source_result", source_id=source_id, status=status, count=count, elapsed_ms=1200, **over)


def scan(engine, lines, run_id=1, error=None):
    return SourceScanStage(Scripted(lines, error), SourcesStore(engine), InboxSink(engine), NetworkLogSink(engine),
                           results=ScanResultsStore(engine)).run(run_id)


def rows(engine):
    with engine.connect() as conn:
        return {r.source_id: r for r in conn.execute(select(R).order_by(R.c.id))}


def test_each_source_gets_a_row_with_what_it_returned(engine):
    good, cut, down = (add_source(engine, n) for n in ("good", "cut", "down"))
    scan(engine, [job_line(good), job_line(good, "https://jobs.example.com/2"), answer(good, "reachable", 2, pages_read=1, http_status=200, postings_found=9),
                  answer(cut, "partial", 30, pages_read=3, truncated=True, truncation_reason="page-cap", postings_found=300), answer(down, "network", error_code="ENOTFOUND")], run_id=7)
    got = rows(engine)
    assert (got[good].run_id, got[good].status, got[good].postings_found, got[good].postings_recent, got[good].postings_new) == (7, "reachable", 9, 2, 2)
    assert (got[good].http_status, got[good].duration_ms, got[good].truncated, got[good].pages_read) == (200, 1200, 0, 1)
    assert (got[cut].truncated, got[cut].truncation_reason, got[cut].postings_found, got[cut].postings_new) == (1, "page-cap", 300, 0)
    assert got[down].source_name == "down"  # the name in the list, not the provider
    assert (got[down].status, got[down].error_code) == ("network", "ENOTFOUND")


def test_a_posting_that_was_seen_before_is_found_but_not_new(engine):
    a = add_source(engine, "alpha")
    scan(engine, [job_line(a), answer(a, "reachable", 1)], run_id=1)
    scan(engine, [job_line(a), answer(a, "reachable", 1)], run_id=2)
    assert (rows(engine)[a].run_id, rows(engine)[a].postings_found, rows(engine)[a].postings_new) == (2, 1, 0)


def test_rows_appear_while_the_scan_is_still_running(engine):
    a, b = add_source(engine, "alpha"), add_source(engine, "beta")
    seen = []

    class Slow:
        def scan(self, request):
            yield answer(a, "empty")
            seen.append(set(rows(engine)))
            yield answer(b, "empty")

    SourceScanStage(Slow(), SourcesStore(engine), InboxSink(engine), results=ScanResultsStore(engine)).run(1)
    assert seen == [{a}] and set(rows(engine)) == {a, b}


def test_sources_without_an_answer_are_listed_as_not_reached_when_the_scanner_dies(engine):
    a, b = add_source(engine, "alpha"), add_source(engine, "beta")
    with pytest.raises(ScannerError):
        scan(engine, [answer(a, "empty")], error=ScannerError("gone"))
    assert {k: r.status for k, r in rows(engine).items()} == {a: "empty", b: "not_reached"}


def test_only_the_newest_scans_are_kept(engine):
    store, source = ScanResultsStore(engine), ScannedSource(1, "alpha", "lever")
    for _ in range(4):
        with engine.begin() as conn:
            cycle = conn.execute(insert(tables.scan_cycles).values(run_id=1)).inserted_primary_key[0]
        store.record(cycle, 1, source, answer(1, "empty"), 0)
    assert store.prune(keep=2) == 2
    with engine.connect() as conn:
        assert conn.execute(select(R.c.scan_cycle_id).order_by(R.c.id)).scalars().all() == [3, 4]


def test_a_history_row_that_cannot_be_written_never_costs_the_scan(engine, caplog):
    a = add_source(engine, "alpha")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TRIGGER t BEFORE INSERT ON scan_source_results BEGIN SELECT RAISE(ABORT, 'no'); END")
    summary = scan(engine, [job_line(a), answer(a, "reachable", 1)])
    assert summary.postings == 1 and "scan result was not recorded" in caplog.text


def test_a_source_the_scan_had_no_budget_left_for_is_listed_as_not_reached(engine):
    a = add_source(engine, "alpha")
    skipped = answer(a, "timeout", truncated=True, truncation_reason="run-budget")
    summary = scan(engine, [skipped, answer(a, "reachable", 5)])  # only the first answer of a source counts
    assert rows(engine)[a].status == "not_reached" and (summary.sources_ok, summary.skipped_lines) == (0, 1)
